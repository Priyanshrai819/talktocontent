import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

DATA_DIR = Path(
    os.getenv("APP_DATA_DIR") or (Path(__file__).resolve().parent.parent / "data")
)
DATA_DIR.mkdir(parents=True, exist_ok=True)
DB_PATH = DATA_DIR / "app.db"


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db() -> None:
    with _conn() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS chats (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                updated_at INTEGER NOT NULL
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                sources TEXT NOT NULL DEFAULT '[]',
                created_at INTEGER NOT NULL,
                FOREIGN KEY (chat_id) REFERENCES chats(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS chat_sources (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                chat_id TEXT NOT NULL,
                name TEXT NOT NULL,
                kind TEXT NOT NULL,
                chunks INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL,
                FOREIGN KEY (chat_id) REFERENCES chats(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            """
        )


def get_settings() -> Dict[str, str]:
    defaults = {
        "groq_api_key": "",
        "model": "openai/gpt-oss-120b",
        "top_k": "5",
        "style": "balanced",
    }
    with _conn() as conn:
        rows = conn.execute("SELECT key, value FROM settings").fetchall()
        for row in rows:
            defaults[row["key"]] = row["value"]
    return defaults


def save_settings(updates: Dict[str, Any]) -> Dict[str, str]:
    with _conn() as conn:
        for k, v in updates.items():
            if v is None:
                continue
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (k, str(v)),
            )
    return get_settings()


def create_chat(chat_id: str, title: str = "New Chat") -> Dict[str, Any]:
    now = int(time.time())
    with _conn() as conn:
        conn.execute(
            "INSERT INTO chats (id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
            (chat_id, title, now, now),
        )
    return {"id": chat_id, "title": title, "created_at": now, "updated_at": now}


def list_chats() -> List[Dict[str, Any]]:
    with _conn() as conn:
        rows = conn.execute(
            "SELECT id, title, created_at, updated_at FROM chats ORDER BY updated_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def get_chat(chat_id: str) -> Optional[Dict[str, Any]]:
    with _conn() as conn:
        chat = conn.execute(
            "SELECT id, title, created_at, updated_at FROM chats WHERE id = ?",
            (chat_id,),
        ).fetchone()
        if not chat:
            return None

        msgs = conn.execute(
            "SELECT id, role, content, sources, created_at FROM messages "
            "WHERE chat_id = ? ORDER BY id ASC",
            (chat_id,),
        ).fetchall()

        srcs = conn.execute(
            "SELECT id, name, kind, chunks, created_at FROM chat_sources "
            "WHERE chat_id = ? ORDER BY id ASC",
            (chat_id,),
        ).fetchall()

    return {
        **dict(chat),
        "messages": [
            {**dict(m), "sources": json.loads(m["sources"])} for m in msgs
        ],
        "sources": [dict(s) for s in srcs],
    }


def update_chat_title(chat_id: str, title: str) -> None:
    with _conn() as conn:
        conn.execute(
            "UPDATE chats SET title = ?, updated_at = ? WHERE id = ?",
            (title, int(time.time()), chat_id),
        )


def add_message(
    chat_id: str,
    role: str,
    content: str,
    sources: Optional[List[Dict[str, str]]] = None,
) -> None:
    now = int(time.time())
    with _conn() as conn:
        conn.execute(
            "INSERT INTO messages (chat_id, role, content, sources, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (chat_id, role, content, json.dumps(sources or []), now),
        )
        conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (now, chat_id))


def add_chat_source(chat_id: str, name: str, kind: str, chunks: int) -> None:
    now = int(time.time())
    with _conn() as conn:
        conn.execute(
            "INSERT INTO chat_sources (chat_id, name, kind, chunks, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (chat_id, name, kind, chunks, now),
        )
        conn.execute("UPDATE chats SET updated_at = ? WHERE id = ?", (now, chat_id))


def delete_chat(chat_id: str) -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM messages WHERE chat_id = ?", (chat_id,))
        conn.execute("DELETE FROM chat_sources WHERE chat_id = ?", (chat_id,))
        conn.execute("DELETE FROM chats WHERE id = ?", (chat_id,))


def clear_all_data() -> None:
    with _conn() as conn:
        conn.execute("DELETE FROM messages")
        conn.execute("DELETE FROM chat_sources")
        conn.execute("DELETE FROM chats")