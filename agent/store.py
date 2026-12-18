"""Durable outbox on SQLite.

Every reading is written to disk before any attempt to send it, so nothing
is lost when the network drops, the power goes out or the container is
restarted. Records leave the outbox only after the server confirms them.

SD-card friendly: WAL journal with synchronous=NORMAL, and a hard cap on the
number of stored rows (oldest are dropped first) so the disk never fills up.
"""

from __future__ import annotations

import json
import sqlite3
import threading
import time


class Outbox:
    def __init__(self, path: str, max_rows: int):
        self.max_rows = max_rows
        self.dropped = 0
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS outbox ("
            " id INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL, body TEXT NOT NULL)"
        )
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS dead_letter ("
            " id INTEGER PRIMARY KEY, created_at REAL NOT NULL, failed_at REAL NOT NULL,"
            " reason TEXT NOT NULL, body TEXT NOT NULL)"
        )

    def put(self, record: dict) -> None:
        with self._lock:
            self._db.execute(
                "INSERT INTO outbox (created_at, body) VALUES (?, ?)",
                (time.time(), json.dumps(record, separators=(",", ":"))),
            )
            excess = self._count("outbox") - self.max_rows
            if excess > 0:
                self._db.execute(
                    "DELETE FROM outbox WHERE id IN (SELECT id FROM outbox ORDER BY id LIMIT ?)",
                    (excess,),
                )
                self.dropped += excess

    def peek(self, limit: int) -> list[tuple[int, dict]]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, body FROM outbox ORDER BY id LIMIT ?", (limit,)
            ).fetchall()
        return [(row_id, json.loads(body)) for row_id, body in rows]

    def ack(self, ids: list[int]) -> None:
        if not ids:
            return
        with self._lock:
            self._db.executemany("DELETE FROM outbox WHERE id = ?", [(i,) for i in ids])

    def dead_letter(self, ids: list[int], reason: str) -> None:
        """Moves records the server will never accept out of the way, keeping them for review."""
        if not ids:
            return
        marks = ",".join("?" * len(ids))
        with self._lock:
            self._db.execute("BEGIN")
            try:
                self._db.execute(
                    f"INSERT INTO dead_letter (id, created_at, failed_at, reason, body)"
                    f" SELECT id, created_at, ?, ?, body FROM outbox WHERE id IN ({marks})",
                    (time.time(), reason[:500], *ids),
                )
                self._db.execute(f"DELETE FROM outbox WHERE id IN ({marks})", ids)
            except Exception:
                self._db.execute("ROLLBACK")
                raise
            self._db.execute("COMMIT")

    def _count(self, table: str) -> int:
        return self._db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]

    def size(self) -> int:
        with self._lock:
            return self._count("outbox")

    def dead_size(self) -> int:
        with self._lock:
            return self._count("dead_letter")

    def close(self) -> None:
        with self._lock:
            self._db.close()
