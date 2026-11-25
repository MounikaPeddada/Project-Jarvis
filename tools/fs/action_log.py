"""
action_log.py - records every file change so it can be undone.
Uses the same SQLite database as the rest of Jarvis (table: file_actions).
"""
from __future__ import annotations

import threading
import uuid
from typing import Dict, Iterable, List, Optional

from memory.database import DatabaseManager

_lock = threading.Lock()
_table_ready = False


def _conn():
    global _table_ready
    conn = DatabaseManager().get_connection()
    if not _table_ready:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS file_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id TEXT NOT NULL,
                op TEXT NOT NULL,
                src TEXT,
                dst TEXT,
                backup TEXT,
                status TEXT DEFAULT 'done' CHECK(status IN ('done', 'undone')),
                timestamp DATETIME DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_file_actions_batch ON file_actions(batch_id)")
        conn.commit()
        _table_ready = True
    return conn


def new_batch_id() -> str:
    return uuid.uuid4().hex[:12]


def log_action(op: str, src: Optional[str] = None, dst: Optional[str] = None,
               backup: Optional[str] = None, batch_id: Optional[str] = None) -> int:
    """Record one change. Actions sharing a batch_id are undone together."""
    batch_id = batch_id or new_batch_id()
    with _lock:
        conn = _conn()
        cur = conn.execute(
            "INSERT INTO file_actions (batch_id, op, src, dst, backup) VALUES (?, ?, ?, ?, ?)",
            (batch_id, op, src, dst, backup),
        )
        conn.commit()
        return cur.lastrowid


def latest_batch() -> List[Dict]:
    """Rows of the most recent not-yet-undone batch, newest first."""
    with _lock:
        conn = _conn()
        row = conn.execute(
            "SELECT batch_id FROM file_actions WHERE status = 'done' ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if not row:
            return []
        rows = conn.execute(
            "SELECT * FROM file_actions WHERE batch_id = ? AND status = 'done' ORDER BY id DESC",
            (row["batch_id"],),
        ).fetchall()
        return [dict(r) for r in rows]


def mark_undone(ids: Iterable[int]) -> None:
    ids = list(ids)
    if not ids:
        return
    with _lock:
        conn = _conn()
        conn.executemany("UPDATE file_actions SET status = 'undone' WHERE id = ?", [(i,) for i in ids])
        conn.commit()
