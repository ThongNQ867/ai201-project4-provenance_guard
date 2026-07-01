"""
storage.py — SQLite-backed storage for Provenance Guard.

Two tables:
  content    — one row per submission, holds current status (classified / under_review)
  audit_log  — append-only structured log of every decision and appeal event
"""

import sqlite3
import os
from datetime import datetime, timezone
from contextlib import contextmanager

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "provenance.db")


def _now():
    return datetime.now(timezone.utc).isoformat()


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db():
    with get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS content (
                content_id TEXT PRIMARY KEY,
                creator_id TEXT NOT NULL,
                text TEXT NOT NULL,
                llm_score REAL,
                stylo_score REAL,
                confidence REAL,
                attribution TEXT,
                label TEXT,
                status TEXT NOT NULL DEFAULT 'classified',
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS audit_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                content_id TEXT NOT NULL,
                creator_id TEXT,
                event_type TEXT NOT NULL,
                timestamp TEXT NOT NULL,
                attribution TEXT,
                confidence REAL,
                llm_score REAL,
                stylo_score REAL,
                status TEXT,
                appeal_reasoning TEXT
            )
        """)


def insert_content(content_id, creator_id, text, llm_score, stylo_score,
                    confidence, attribution, label, status="classified"):
    created_at = _now()
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO content
               (content_id, creator_id, text, llm_score, stylo_score,
                confidence, attribution, label, status, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (content_id, creator_id, text, llm_score, stylo_score,
             confidence, attribution, label, status, created_at),
        )
    return created_at


def get_content(content_id):
    with get_conn() as conn:
        row = conn.execute(
            "SELECT * FROM content WHERE content_id = ?", (content_id,)
        ).fetchone()
        return dict(row) if row else None


def update_content_status(content_id, status):
    with get_conn() as conn:
        conn.execute(
            "UPDATE content SET status = ? WHERE content_id = ?",
            (status, content_id),
        )


def insert_audit_entry(content_id, creator_id, event_type, attribution=None,
                        confidence=None, llm_score=None, stylo_score=None,
                        status=None, appeal_reasoning=None):
    with get_conn() as conn:
        conn.execute(
            """INSERT INTO audit_log
               (content_id, creator_id, event_type, timestamp, attribution,
                confidence, llm_score, stylo_score, status, appeal_reasoning)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (content_id, creator_id, event_type, _now(), attribution,
             confidence, llm_score, stylo_score, status, appeal_reasoning),
        )


def get_log(limit=50):
    with get_conn() as conn:
        rows = conn.execute(
            "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]
