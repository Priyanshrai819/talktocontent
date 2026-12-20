import asyncio
import json
import multiprocessing
import os
import queue
import threading
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import List, Optional

import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, File, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

import database as db
from rag_engine import UniversalRAG

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

rag: UniversalRAG | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global rag
    db.init_db()
    rag = UniversalRAG()
    threading.Thread(target=rag.warmup, daemon=True).start()
    yield
    if rag:
        rag.close()


app = FastAPI(lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


class SettingsUpdate(BaseModel):
    groq_api_key: Optional[str] = None
    model: Optional[str] = None
    top_k: Optional[int] = None
    style: Optional[str] = None


class YouTubeRequest(BaseModel):
    url: str


class ChatMessageRequest(BaseModel):
    question: str


def _effective_api_key() -> str:
    s = db.get_settings()
    return (s.get("groq_api_key") or "").strip() or os.getenv("GROQ_API_KEY", "").strip()


@app.get("/health")
def health():
    return {
        "status": "ok",
        "model_ready": bool(rag and rag.model_ready),
        "has_api_key": bool(_effective_api_key()),
    }


@app.get("/settings")
def get_settings():
    s = db.get_settings()
    return {
        "groq_api_key": s.get("groq_api_key", ""),
        "has_env_key": bool(os.getenv("GROQ_API_KEY")),
        "model": s.get("model", "openai/gpt-oss-120b"),
        "top_k": int(s.get("top_k", "5")),
        "style": s.get("style", "balanced"),
    }


@app.post("/settings")
def update_settings(payload: SettingsUpdate):
    updates = payload.model_dump(exclude_none=True)
    saved = db.save_settings(updates)
    return {
        "groq_api_key": saved.get("groq_api_key", ""),
        "has_env_key": bool(os.getenv("GROQ_API_KEY")),
        "model": saved.get("model", "openai/gpt-oss-120b"),
        "top_k": int(saved.get("top_k", "5")),
        "style": saved.get("style", "balanced"),
    }


@app.get("/chats")
def list_chats():
    return {"chats": db.list_chats()}


@app.post("/chats")
def create_chat():
    return db.create_chat(str(uuid.uuid4()))


@app.get("/chats/{chat_id}")
def get_chat(chat_id: str):
    chat = db.get_chat(chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found.")
    return chat


@app.delete("/chats/{chat_id}")
def delete_chat(chat_id: str):
    if rag:
        rag.delete_chat_vectors(chat_id)
    db.delete_chat(chat_id)
    return {"status": "deleted"}


@app.delete("/chats")
def clear_all_chats():
    if rag:
        rag.reset_all_vectors()
    db.clear_all_data()
    return {"status": "cleared"}


@app.post("/chats/{chat_id}/upload")
async def upload_files(chat_id: str, files: List[UploadFile] = File(...)):
    if not db.get_chat(chat_id):
        db.create_chat(chat_id)

    results = []
    total_chunks = 0

    for f in files:
        raw = await f.read()
        if not raw:
            continue
        indexed = await asyncio.to_thread(rag.ingest_file, chat_id, f.filename, raw)
        for doc_name, count in indexed:
            db.add_chat_source(chat_id, doc_name, "file", count)
            results.append({"name": doc_name, "chunks": count})
            total_chunks += count

    if not results:
        raise HTTPException(
            status_code=400,
            detail="Could not extract readable text from the uploaded file(s).",
        )

    chat = db.get_chat(chat_id)
    if chat and chat["title"] == "New Chat":
        db.update_chat_title(chat_id, results[0]["name"][:42])

    return {"indexed": results, "total_chunks": total_chunks}


@app.post("/chats/{chat_id}/youtube")
async def ingest_youtube(chat_id: str, req: YouTubeRequest):
    url = req.url.strip()
    if not url:
        raise HTTPException(status_code=400, detail="URL is required.")
    if not db.get_chat(chat_id):
        db.create_chat(chat_id)

    q: queue.Queue = queue.Queue()

    def worker():
        try:
            indexed = rag.ingest_youtube(
                chat_id=chat_id,
                url=url,
                log_cb=lambda m: q.put({"type": "log", "message": m}),
                progress_cb=lambda v: q.put({"type": "progress", "value": v}),
            )
            total_chunks = 0
            for title, count in indexed:
                db.add_chat_source(chat_id, title, "youtube", count)
                total_chunks += count

            chat = db.get_chat(chat_id)
            if chat and chat["title"] == "New Chat" and indexed:
                db.update_chat_title(chat_id, indexed[0][0][:42])

            q.put(
                {
                    "type": "done",
                    "videos": len(indexed),
                    "total_chunks": total_chunks,
                }
            )
        except Exception as e:
            q.put({"type": "error", "message": str(e)})
        finally:
            q.put(None)

    threading.Thread(target=worker, daemon=True).start()

    async def stream():
        while True:
            try:
                item = q.get_nowait()
            except queue.Empty:
                await asyncio.sleep(0.05)
                continue
            if item is None:
                break
            yield f"data: {json.dumps(item)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.post("/chats/{chat_id}/chat")
async def stream_chat(chat_id: str, req: ChatMessageRequest):
    question = req.question.strip()
    if not question:
        raise HTTPException(status_code=400, detail="Question cannot be empty.")

    api_key = _effective_api_key()
    if not api_key:
        raise HTTPException(
            status_code=400,
            detail="Missing Groq API key. Click Settings in the bottom-left to add your key.",
        )

    chat = db.get_chat(chat_id)
    if not chat:
        db.create_chat(chat_id)
        chat = db.get_chat(chat_id)

    prior_history = [
        {"role": m["role"], "content": m["content"]} for m in chat["messages"]
    ]
    has_sources = len(chat["sources"]) > 0

    db.add_message(chat_id, "user", question)
    if chat["title"] == "New Chat":
        short_title = question[:44] + ("..." if len(question) > 44 else "")
        db.update_chat_title(chat_id, short_title)

    settings = db.get_settings()
    model = settings.get("model", "openai/gpt-oss-120b")
    top_k = int(settings.get("top_k", "5"))
    style = settings.get("style", "balanced")

    q: queue.Queue = queue.Queue()

    def worker():
        full_answer: List[str] = []
        used_sources: List[dict] = []
        try:
            for event in rag.stream_chat(
                chat_id=chat_id,
                question=question,
                history=prior_history,
                has_sources=has_sources,
                api_key=api_key,
                model=model,
                top_k=top_k,
                style=style,
            ):
                if event["type"] == "sources":
                    used_sources = event["sources"]
                elif event["type"] == "token":
                    full_answer.append(event["text"])
                q.put(event)

            final_text = "".join(full_answer).strip() or "I couldn't generate a response."
            db.add_message(chat_id, "assistant", final_text, used_sources)
            q.put({"type": "done"})
        except Exception as e:
            q.put({"type": "error", "message": str(e)})
        finally:
            q.put(None)

    threading.Thread(target=worker, daemon=True).start()

    async def event_stream():
        while True:
            try:
                item = q.get_nowait()
            except queue.Empty:
                await asyncio.sleep(0.015)
                continue
            if item is None:
                break
            yield f"data: {json.dumps(item)}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


if __name__ == "__main__":
    multiprocessing.freeze_support()
    uvicorn.run(app, host="127.0.0.1", port=8765, log_level="warning")