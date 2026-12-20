import io
import os
import re
import tempfile
import threading
import time
import uuid
import zipfile
from pathlib import Path
from typing import Callable, Dict, Generator, List, Tuple

from fastembed import TextEmbedding
from groq import Groq
from langchain_text_splitters import RecursiveCharacterTextSplitter
from markitdown import MarkItDown
from pypdf import PdfReader
from pytubefix import Playlist, YouTube
from qdrant_client import QdrantClient
from qdrant_client.models import (
    Distance,
    FieldCondition,
    Filter,
    FilterSelector,
    MatchValue,
    PointStruct,
    VectorParams,
)
from youtube_transcript_api import YouTubeTranscriptApi

DATA_DIR = Path(
    os.getenv("APP_DATA_DIR") or (Path(__file__).resolve().parent.parent / "data")
)
QDRANT_PATH = DATA_DIR / "qdrant_db"

PLAIN_TEXT_EXTS = {
    ".txt", ".md", ".markdown", ".csv", ".json", ".xml", ".yaml", ".yml",
    ".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".css", ".sql", ".log",
    ".java", ".c", ".cpp", ".h", ".go", ".rs", ".sh", ".env",
}


class UniversalRAG:
    def __init__(self):
        QDRANT_PATH.mkdir(parents=True, exist_ok=True)
        self.qdrant = QdrantClient(path=str(QDRANT_PATH))
        self.collection_name = "universal_rag"
        self.embedding_size = 384
        self.embed_model: TextEmbedding | None = None
        self._model_lock = threading.Lock()
        self.model_ready = False

        self.splitter = RecursiveCharacterTextSplitter(
            chunk_size=1000,
            chunk_overlap=150,
        )
        self._ensure_collection()

    def _ensure_collection(self) -> None:
        if not self.qdrant.collection_exists(self.collection_name):
            self.qdrant.create_collection(
                collection_name=self.collection_name,
                vectors_config=VectorParams(
                    size=self.embedding_size,
                    distance=Distance.COSINE,
                ),
            )

    def warmup(self) -> None:
        with self._model_lock:
            if self.embed_model is None:
                self.embed_model = TextEmbedding(
                    model_name="sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
                )
                self.model_ready = True

    def close(self) -> None:
        try:
            self.qdrant.close()
        except Exception:
            pass

    @staticmethod
    def _extract_video_id(url: str) -> str | None:
        m = re.search(r"(?:v=|/embed/|/shorts/|youtu\.be/)([A-Za-z0-9_-]{11})", url)
        return m.group(1) if m else None

    @staticmethod
    def _fetch_youtube_transcript(video_id: str) -> str:
        # Compatible with both youtube-transcript-api v1.x and v0.6.x
        if hasattr(YouTubeTranscriptApi, "list_transcripts"):
            transcript_list = YouTubeTranscriptApi.list_transcripts(video_id)
        else:
            transcript_list = YouTubeTranscriptApi().list(video_id)

        try:
            fetched = transcript_list.find_transcript(["en", "en-IN", "en-US"]).fetch()
        except Exception:
            target = None
            try:
                target = transcript_list.find_transcript(["hi", "hi-IN"])
            except Exception:
                for t in transcript_list:
                    target = t
                    break
            if target is None:
                return ""
            if getattr(target, "is_translatable", False):
                try:
                    fetched = target.translate("en").fetch()
                except Exception:
                    fetched = target.fetch()
            else:
                fetched = target.fetch()

        parts: List[str] = []
        for item in fetched:
            txt = (
                getattr(item, "text", None)
                or (item.get("text") if isinstance(item, dict) else "")
            )
            if txt:
                parts.append(txt.strip())
        return " ".join(parts)

    def _extract_single_file(self, filename: str, raw_bytes: bytes) -> List[Tuple[str, str]]:
        ext = Path(filename).suffix.lower()

        if ext == ".zip":
            extracted: List[Tuple[str, str]] = []
            with zipfile.ZipFile(io.BytesIO(raw_bytes)) as zf:
                for member in zf.namelist():
                    if member.endswith("/") or member.startswith("__MACOSX"):
                        continue
                    try:
                        extracted.extend(
                            self._extract_single_file(Path(member).name, zf.read(member))
                        )
                    except Exception:
                        continue
            return extracted

        if ext in PLAIN_TEXT_EXTS:
            text = raw_bytes.decode("utf-8", errors="ignore").strip()
            return [(filename, text)] if text else []

        if ext == ".pdf":
            reader = PdfReader(io.BytesIO(raw_bytes))
            pages = [(p.extract_text() or "").strip() for p in reader.pages]
            text = "\n\n".join(p for p in pages if p)
            return [(filename, text)] if text else []

        # DOCX, PPTX, XLSX fallback via MarkItDown
        md = MarkItDown()
        tmp_path = None
        try:
            with tempfile.NamedTemporaryFile(delete=False, suffix=ext or ".bin") as tmp:
                tmp.write(raw_bytes)
                tmp_path = tmp.name
            res = md.convert(tmp_path)
            text = (res.text_content or "").strip()
            return [(filename, text)] if text else []
        finally:
            if tmp_path and os.path.exists(tmp_path):
                os.remove(tmp_path)

    def _index_text(self, chat_id: str, title: str, text: str, url: str = "") -> int:
        self.warmup()
        chunks = self.splitter.split_text(text)
        if not chunks:
            return 0

        vectors = [v.tolist() for v in self.embed_model.embed(chunks, batch_size=64)]
        points = [
            PointStruct(
                id=str(uuid.uuid5(uuid.NAMESPACE_DNS, f"{chat_id}_{title}_{i}_{time.time_ns()}")),
                vector=vec,
                payload={
                    "chat_id": chat_id,
                    "title": title,
                    "url": url,
                    "chunk_index": i,
                    "text": chunks[i],
                },
            )
            for i, vec in enumerate(vectors)
        ]

        for start in range(0, len(points), 128):
            self.qdrant.upsert(
                collection_name=self.collection_name,
                points=points[start : start + 128],
            )
        return len(points)

    def ingest_file(self, chat_id: str, filename: str, raw_bytes: bytes) -> List[Tuple[str, int]]:
        docs = self._extract_single_file(filename, raw_bytes)
        indexed: List[Tuple[str, int]] = []
        for doc_name, text in docs:
            count = self._index_text(chat_id=chat_id, title=doc_name, text=text)
            if count > 0:
                indexed.append((doc_name, count))
        return indexed

    def ingest_youtube(
        self,
        chat_id: str,
        url: str,
        log_cb: Callable[[str], None],
        progress_cb: Callable[[float], None],
    ) -> List[Tuple[str, int]]:
        self.warmup()
        video_urls = [url]
        if "list=" in url:
            try:
                pl = Playlist(url)
                urls = list(pl.video_urls)
                if urls:
                    video_urls = urls
            except Exception:
                pass

        total = len(video_urls)
        log_cb(f"Found {total} video(s). Fetching transcripts...")
        indexed: List[Tuple[str, int]] = []

        for idx, video_url in enumerate(video_urls, start=1):
            try:
                vid = self._extract_video_id(video_url)
                if not vid:
                    log_cb(f"[{idx}/{total}] Skipped (invalid YouTube URL)")
                    progress_cb(idx / total)
                    continue

                watch_url = f"https://www.youtube.com/watch?v={vid}"
                try:
                    title = YouTube(watch_url).title or f"Video {idx}"
                except Exception:
                    title = f"Video {idx}"

                transcript_text = self._fetch_youtube_transcript(vid)
                if len(transcript_text) < 100:
                    log_cb(f"[{idx}/{total}] Skipped (no transcript): {title}")
                else:
                    full_doc = f"Video Title: {title}\n\n{transcript_text}"
                    chunks = self._index_text(
                        chat_id=chat_id, title=title, text=full_doc, url=watch_url
                    )
                    indexed.append((title, chunks))
                    log_cb(f"[{idx}/{total}] Indexed: {title} ({chunks} chunks)")
                    if total > 1:
                        time.sleep(1.0)
            except Exception as e:
                log_cb(f"[{idx}/{total}] Skipped ({e})")
            progress_cb(idx / total)

        return indexed

    def delete_chat_vectors(self, chat_id: str) -> None:
        self.qdrant.delete(
            collection_name=self.collection_name,
            points_selector=FilterSelector(
                filter=Filter(
                    must=[FieldCondition(key="chat_id", match=MatchValue(value=chat_id))]
                )
            ),
        )

    def reset_all_vectors(self) -> None:
        if self.qdrant.collection_exists(self.collection_name):
            self.qdrant.delete_collection(self.collection_name)
        self._ensure_collection()

    def retrieve(self, chat_id: str, question: str, top_k: int = 5):
        self.warmup()
        query_vec = next(self.embed_model.embed([question])).tolist()
        return self.qdrant.query_points(
            collection_name=self.collection_name,
            query=query_vec,
            query_filter=Filter(
                must=[FieldCondition(key="chat_id", match=MatchValue(value=chat_id))]
            ),
            limit=top_k,
            score_threshold=0.18,
            with_payload=True,
        ).points

    def stream_chat(
        self,
        chat_id: str,
        question: str,
        history: List[Dict[str, str]],
        has_sources: bool,
        api_key: str,
        model: str = "openai/gpt-oss-120b",
        top_k: int = 5,
        style: str = "balanced",
    ) -> Generator[Dict, None, None]:
        style_map = {
            "concise": "Be concise and direct. Highlight key points cleanly.",
            "balanced": "Give clear, well-structured answers using Markdown when helpful.",
            "detailed": "Give thorough explanations with clear structure and details strictly from the source.",
        }
        style_note = style_map.get(style, style_map["balanced"])

        sources: List[Dict[str, str]] = []
        if has_sources:
            hits = self.retrieve(chat_id=chat_id, question=question, top_k=top_k)
            if hits:
                context = "\n---\n".join(
                    f"[{h.payload['title']}]: {h.payload['text']}" for h in hits
                )
                seen = set()
                for h in hits:
                    key = (h.payload["title"], h.payload.get("url", ""))
                    if key not in seen:
                        seen.add(key)
                        sources.append({"title": key[0], "url": key[1]})

                system_prompt = (
                    f"{style_note} Answer strictly and ONLY using facts explicitly stated in the provided context. "
                    "Respond in the same language or style the user asked in (e.g., English or Hinglish). "
                    "Do not invent extra steps, sub-details, or assumptions to make the answer look more complete. "
                    "If the answer is not in the context, state clearly that it is not mentioned.\n\n"
                    f"Context:\n{context}"
                )
            else:
                system_prompt = (
                    f"{style_note} The user attached documents or videos to this chat, but no relevant passages "
                    "matched this question. Reply in the user's language and clearly say that this information "
                    "was not found in the attached sources."
                )
        else:
            system_prompt = (
                f"You are a fast, helpful AI assistant. {style_note} "
                "Respond in the same language or style the user writes in."
            )

        yield {"type": "sources", "sources": sources}

        messages = [{"role": "system", "content": system_prompt}]
        for msg in history[-6:]:
            messages.append({"role": msg["role"], "content": msg["content"]})
        messages.append({"role": "user", "content": question})

        gclient = Groq(api_key=api_key)
        stream = gclient.chat.completions.create(
            model=model,
            temperature=0.0 if has_sources else 0.5,
            messages=messages,
            stream=True,
        )

        for chunk in stream:
            delta = chunk.choices[0].delta.content if chunk.choices else None
            if delta:
                yield {"type": "token", "text": delta}