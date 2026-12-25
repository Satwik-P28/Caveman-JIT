"""Clean-room out-of-context SQLite FTS5 evidence store (ev:<hash12>)."""

from __future__ import annotations

import hashlib
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from typing import Any

from ..sandbox.prompt_guard import quarantine_external_text


def default_evidence_db_path(workspace_root: Path | str) -> Path:
    return Path(workspace_root).resolve() / ".cjit" / "evidence.sqlite"


class EvidenceStore:
    """Content-addressed out-of-context storage with FTS5 full-text search and line slicing."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(str(self.db_path), timeout=5.0, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA busy_timeout=5000")
        return con

    def _init_schema(self) -> None:
        with closing(self._connect()) as con:
            con.execute("PRAGMA journal_mode=WAL")
            con.execute(
                """
                CREATE TABLE IF NOT EXISTS blobs (
                    ev_id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    content TEXT NOT NULL,
                    byte_len INTEGER NOT NULL,
                    line_count INTEGER NOT NULL,
                    created_at REAL NOT NULL
                )
                """
            )
            con.execute(
                """
                CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                    ev_id UNINDEXED,
                    line_start UNINDEXED,
                    line_end UNINDEXED,
                    text
                )
                """
            )

    def put(self, content: str, source: str = "tool") -> dict[str, Any]:
        """Store content by content hash and index in FTS5 chunks atomically."""
        raw = content.encode("utf-8", errors="replace")
        ev_id = f"ev:{hashlib.sha256(raw).hexdigest()[:12]}"
        lines = content.splitlines()
        line_count = len(lines)
        with closing(self._connect()) as con:
            try:
                con.execute("BEGIN IMMEDIATE")
                cur = con.execute(
                    "INSERT OR IGNORE INTO blobs (ev_id, source, content, byte_len, line_count, created_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (ev_id, source, content, len(raw), line_count, time.time()),
                )
                if cur.rowcount == 1:
                    chunk_size = 40
                    for start in range(0, max(1, line_count), chunk_size):
                        chunk_lines = lines[start : start + chunk_size]
                        con.execute(
                            "INSERT INTO chunks_fts (ev_id, line_start, line_end, text) VALUES (?, ?, ?, ?)",
                            (ev_id, start + 1, start + len(chunk_lines), "\n".join(chunk_lines)),
                        )
                con.execute("COMMIT")
            except Exception:
                if con.in_transaction:
                    con.execute("ROLLBACK")
                raise
        return {
            "ev_id": ev_id,
            "source": source,
            "bytes": len(raw),
            "lines": line_count,
        }

    def get(
        self,
        ev_id: str,
        *,
        line_start: int | None = None,
        line_end: int | None = None,
        max_chars: int = 8000,
        quarantine: bool = True,
    ) -> dict[str, Any] | None:
        with closing(self._connect()) as con:
            row = con.execute(
                "SELECT ev_id, source, content, byte_len, line_count, created_at FROM blobs WHERE ev_id = ?",
                (ev_id,),
            ).fetchone()
        if row is None:
            return None
        content = row["content"]
        if line_start is not None or line_end is not None:
            lines = content.splitlines()
            s = max(1, line_start or 1) - 1
            e = min(len(lines), line_end or len(lines))
            content = "\n".join(f"{i}: {ln}" for i, ln in enumerate(lines[s:e], s + 1))
        truncated = len(content) > max_chars
        slice_text = content[:max_chars]
        inj_flagged = False
        warnings: list[str] = []
        if quarantine:
            q = quarantine_external_text(slice_text, source=str(row["source"]))
            slice_text = q["data"]
            inj_flagged = bool(q["injection_flagged"])
            warnings = list(q["warnings"])
        return {
            "ev_id": row["ev_id"],
            "source": row["source"],
            "total_bytes": row["byte_len"],
            "total_lines": row["line_count"],
            "truncated": truncated,
            "injection_flagged": inj_flagged,
            "warnings": warnings,
            "content": slice_text,
        }

    def search(self, query: str, limit: int = 10) -> list[dict[str, Any]]:
        # Strip null/control chars and quote tokens safely for FTS5
        cleaned_query = "".join(ch if (ch >= " " or ch == "\t") else " " for ch in query)
        tokens = [t.replace('"', "") for t in cleaned_query.split()]
        tokens = [t for t in tokens if t]
        if not tokens:
            return []
        fts_query = " OR ".join(f'"{t}"' for t in tokens)
        with closing(self._connect()) as con:
            rows = con.execute(
                """
                SELECT ev_id, line_start, line_end,
                       snippet(chunks_fts, 3, '[', ']', '...', 24) AS snip,
                       bm25(chunks_fts) AS rank
                FROM chunks_fts
                WHERE chunks_fts MATCH ?
                ORDER BY rank ASC
                LIMIT ?
                """,
                (fts_query, limit),
            ).fetchall()
        return [
            {
                "ev_id": r["ev_id"],
                "lines": f"{r['line_start']}-{r['line_end']}",
                "snippet": r["snip"],
                "rank": r["rank"],
            }
            for r in rows
        ]

    def list_recent(self, limit: int = 20) -> list[dict[str, Any]]:
        with closing(self._connect()) as con:
            rows = con.execute(
                "SELECT ev_id, source, byte_len, line_count, created_at FROM blobs "
                "ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [
            {
                "ev_id": r["ev_id"],
                "source": r["source"],
                "bytes": r["byte_len"],
                "lines": r["line_count"],
                "created_at": r["created_at"],
            }
            for r in rows
        ]
