# talktocontent

**A local-first desktop RAG (Retrieval-Augmented Generation) application for Windows** that lets you chat with documents, code archives, and YouTube videos/playlists in English, Hindi, or Hinglish—powered by local ONNX embeddings, local Qdrant vector storage, persistent SQLite chat memory, and real-time Groq streaming.

[![Download Latest Release](https://img.shields.io/badge/Download-Windows%20Installer%20(.exe)-4f46e5?style=for-the-badge&logo=windows)](https://github.com/Priyanshrai819/talktocontent/releases/latest)
![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-0078D6?style=for-the-badge)
![Electron](https://img.shields.io/badge/Electron-Sidecar%20Architecture-47848F?style=for-the-badge&logo=electron&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Python%203.12-009688?style=for-the-badge&logo=fastapi&logoColor=white)

---

## Why talktocontent?

Most AI document tools either force you to upload private files to third-party cloud storage, lock you into a browser tab, or struggle with Hindi/Hinglish queries over English content. **talktocontent** runs as a native desktop app using an **Electron + Python Sidecar architecture**:

* **Embeddings and vector indexing stay 100% local** on your machine via ONNX (`FastEmbed`) and local `Qdrant`.
* **No terminal or Python installation needed** for end users—the Python RAG engine is compiled into a standalone sidecar binary bundled inside the Windows installer.
* **Strict per-chat isolation and grounded answers** (`temperature=0.0`, cosine score filtering, and clickable citations) keep responses tied directly to your attached sources.

---

## Key Features

### Multi-Format Document & Media Ingestion
* **Documents & Office Files:** Upload or drag-and-drop `PDF`, `DOCX`, `PPTX`, and `XLSX` files directly into any chat (`pypdf` for fast in-memory PDF extraction, `MarkItDown` for structured Office files).
* **Code, Notes & Archives:** Native support for `TXT`, `MD`, `CSV`, `JSON`, `HTML`, `YAML`, source code files (`.py`, `.js`, `.ts`, `.cpp`, `.sql`, etc.), and nested `.zip` archives.
* **YouTube Videos & Full Playlists:** Paste any YouTube video or playlist URL to extract transcripts automatically (supports English, Hindi, and auto-translated captions) with live SSE progress tracking.

### Multilingual Local RAG Engine
* **Cross-Lingual Retrieval:** Uses `sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2` (384-dimensional vectors via FastEmbed ONNX), allowing Hinglish or Hindi questions over English PDFs and videos.
* **Per-Chat Vector Isolation:** Every chat session is filtered strictly by `chat_id` inside Qdrant so sources from one workspace never leak into another.
* **Anti-Hallucination Guardrails:** Enforces cosine similarity thresholds and `temperature=0.0` grounded prompting whenever sources are attached, while switching cleanly to general assistant mode in empty chats.

### Native Desktop Experience
* **Real-Time SSE Streaming:** Word-by-word Markdown rendering (with `marked.js` + `DOMPurify` XSS sanitization) backed by non-blocking background threads and `queue.Queue` pipelines.
* **Persistent Multi-Turn Memory:** SQLite stores chat threads, sliding-window conversation history, indexed source metadata, and user preferences across app restarts.
* **Configurable Models & Controls:** Switch seamlessly between `GPT-OSS 120B`, `Llama 3.3 70B Versatile`, and `Llama 3.1 8B Instant`, customize response styles (`Concise`, `Balanced`, `Detailed`), and tune retrieval `top_k` right inside the Settings modal.
* **Secure Frameless UI:** Dark minimalist workspace with custom window controls, full-window drag-and-drop overlay, keyboard shortcuts (`Ctrl+N`, `Esc`), and strict Electron `contextIsolation` + `preload` IPC boundaries.

---

## System Architecture

`talktocontent` follows the **Desktop Sidecar Pattern**. Electron spawns the local FastAPI backend bound strictly to `127.0.0.1:8765`, polls `/health` until the embedding model warms up, streams responses over HTTP SSE, and terminates the child process tree cleanly on exit.

```text
+-----------------------------------------------------------------------+
|                       Electron Desktop Shell                          |
|                                                                       |
|  +---------------------------+      IPC (contextBridge)               |
|  |   Renderer (index.html)   | <--------------------------> main.js   |
|  |  Tailwind + Marked + SSE  |   minimize / maximize /       |        |
|  +-------------+-------------+   close / openExternal        | spawn  |
|                |                                             | & kill |
|                | HTTP REST & SSE (127.0.0.1:8765)            v        |
+----------------|---------------------------------------------+--------+
                 |                                             |
                 v                                             v
+-----------------------------------------------------------------------+
|                Python Backend Sidecar (FastAPI / Uvicorn)             |
|                                                                       |
|  +---------------+    +-------------------+    +-------------------+  |
|  |  File / YT    | -> |   Text Splitter   | -> |  FastEmbed ONNX   |  |
|  |   Parsers     |    | (1000ch / 150ovl) |    | (384-dim Local)   |  |
|  +---------------+    +-------------------+    +---------+---------+  |
|                                                          |            |
|  +-------------------+                         +---------v---------+  |
|  |  SQLite (app.db)  |                         | Qdrant Local Disk |  |
|  | Chats & Settings  |                         | (Cosine + chat_id)|  |
|  +---------+---------+                         +---------+---------+  |
|            |                                             |            |
|            +---------------------+-----------------------+            |
|                                  v                                    |
|                  +-------------------------------+                    |
|                  |   Groq Streaming LLM Client   |                    |
|                  | (Thread + queue.Queue -> SSE) |                    |
|                  +-------------------------------+                    |
+-----------------------------------------------------------------------+
```

---

## Tech Stack

| Layer | Technologies |
| :--- | :--- |
| **Desktop Shell** | Electron, Node.js (`child_process`, IPC `contextBridge`), electron-builder (NSIS) |
| **Frontend UI** | HTML5, Tailwind CSS, Lucide Icons, Marked.js, DOMPurify |
| **Backend API** | Python 3.12, FastAPI, Uvicorn, Pydantic |
| **Embeddings & Vector DB** | FastEmbed (`paraphrase-multilingual-MiniLM-L12-v2`), ONNX Runtime, Qdrant (local disk) |
| **Document & Video Parsing** | `pypdf`, `markitdown`, `langchain-text-splitters`, `pytubefix`, `youtube-transcript-api` |
| **LLM Inference** | Groq API (`openai/gpt-oss-120b`, `llama-3.3-70b-versatile`, `llama-3.1-8b-instant`) |
| **Database & Packaging** | SQLite3, PyInstaller (`--onedir` sidecar) |

---

## Project Structure

```text
talktocontent/
├── backend/
│   ├── __init__.py
│   ├── database.py         # SQLite schema, chat history, source tracking & settings UPSERT
│   ├── rag_engine.py       # FastEmbed, Qdrant CRUD, file/ZIP/YouTube parsers, Groq streaming
│   └── server.py           # FastAPI app, lifespan warmup, REST & SSE streaming endpoints
├── electron/
│   ├── main.js             # Frameless window lifecycle, dev/prod sidecar spawn & cleanup
│   └── preload.js          # Secure contextBridge exposing window & external-link IPC
├── renderer/
│   └── index.html          # Complete dark-mode desktop UI, SSE consumer, drag-and-drop
├── .gitignore
├── package.json            # Electron scripts & electron-builder NSIS configuration
├── package-lock.json
├── requirements.txt        # Pinned Python dependencies
└── README.md
```

---

## Installation & Quick Start

### Option 1: Standalone Windows Installer (Recommended)
No Python or Node.js required.

1. Download **`talktocontent Setup 1.0.0.exe`** from the [Releases](https://github.com/Priyanshrai819/talktocontent/releases/latest) page.
2. Run the installer *(if Windows SmartScreen appears because the installer is unsigned, click **More info** → **Run anyway**)*.
3. Launch **talktocontent** from your Desktop or Start Menu. Wait a few seconds on first boot while the local multilingual embedding model initializes until the top-right status indicator turns **Ready**.
4. Open **Settings** (bottom-left) and enter your free [Groq API Key](https://console.groq.com/keys).

---

### Option 2: Run from Source (Development Mode)

#### Prerequisites
* Python 3.11 or 3.12 (recommended package manager: [`uv`](https://docs.astral.sh/uv/))
* Node.js 18+ and npm
* A free [Groq API key](https://console.groq.com/keys)

#### Setup Steps
```powershell
# 1. Clone the repository
git clone [https://github.com/Priyanshrai819/talktocontent.git](https://github.com/Priyanshrai819/talktocontent.git)
cd talktocontent

# 2. Create a Python virtual environment and install backend dependencies
uv venv .venv
uv pip install -r requirements.txt

# 3. Install Electron & build dependencies
npm install

# 4. (Optional) Add a fallback .env file in the project root
echo GROQ_API_KEY=gsk_your_api_key_here > .env

# 5. Launch the app (auto-reloads both FastAPI and renderer UI)
npm start
```

---

## Building the Windows `.exe` Installer from Source

The packaging pipeline compiles the Python backend into a self-contained `--onedir` sidecar using PyInstaller, then wraps the Electron shell and sidecar into an NSIS installer via `electron-builder`.

```powershell
# 1. Install PyInstaller inside .venv
uv pip install pyinstaller

# 2. Build the standalone Python sidecar
.\.venv\Scripts\pyinstaller.exe `
  --onedir `
  --noconfirm `
  --clean `
  --name talktocontent `
  --paths backend `
  --distpath engine-dist `
  --collect-submodules uvicorn `
  --collect-all fastembed `
  --collect-all onnxruntime `
  --collect-all tokenizers `
  --collect-all markitdown `
  --collect-all magika `
  backend/server.py

# 3. Package into a Windows NSIS installer
npm run dist
```

The final installer will be generated at:
```text
release\talktocontent Setup 1.0.0.exe
```

---

## Local API Reference

The bundled FastAPI sidecar runs exclusively on `http://127.0.0.1:8765`:

| Method | Endpoint | Description |
| :--- | :--- | :--- |
| `GET` | `/health` | Returns server status, embedding model readiness, and API key status |
| `GET` / `POST` | `/settings` | Reads or updates Groq API key, active model, response style, and `top_k` |
| `GET` / `POST` | `/chats` | Lists all chat threads or creates a new chat session |
| `GET` / `DELETE` | `/chats/{chat_id}` | Fetches full chat messages/sources or deletes a chat and its Qdrant vectors |
| `DELETE` | `/chats` | Clears all SQLite history and resets the Qdrant collection |
| `POST` | `/chats/{chat_id}/upload` | Accepts multipart files (PDF, Office, Text, Code, ZIP) and indexes chunks |
| `POST` | `/chats/{chat_id}/youtube` | Indexes a YouTube video or playlist and streams progress logs via SSE |
| `POST` | `/chats/{chat_id}/chat` | Runs filtered Qdrant retrieval + Groq LLM and streams tokens & citations via SSE |

---

## Data Storage & Privacy

* **Development Mode (`npm start`):** SQLite (`app.db`) and Qdrant vector files are saved inside `./data/` in the project directory.
* **Installed App (`.exe`):** Electron passes `APP_DATA_DIR` automatically so all user data writes safely to `%APPDATA%\talktocontent\data` (avoiding `C:\Program Files` write-permission issues).
* **What Leaves Your Machine:** Only your query, recent chat turns, and the top retrieved text chunks sent to the Groq API for answer generation. Raw files, embeddings, vector databases, and chat history remain local.

---

## Author

Built by **Priyansh Rai** — [GitHub](https://github.com/Priyanshrai819)
