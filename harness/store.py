"""A small, durable memory for the harness (SQLite, one file under state/).

Why: "exactly once". If Sim Hours sends the same order_id, request_id or
webhook-id again, we must return the FIRST answer and not act twice, even
after the harness restarts. Like a receipt book: same receipt number, same
receipt.
"""

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

STATE_DIR = Path(__file__).resolve().parent.parent / "state"


class Store:
    def __init__(self, path: Path | None = None) -> None:
        STATE_DIR.mkdir(exist_ok=True)
        self._db = sqlite3.connect(path or STATE_DIR / "harness.db", check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock:
            self._db.execute(
                "CREATE TABLE IF NOT EXISTS kv ("
                " ns TEXT NOT NULL, k TEXT NOT NULL, v TEXT NOT NULL,"
                " PRIMARY KEY (ns, k))"
            )
            self._db.commit()

    def get(self, ns: str, key: str) -> Any | None:
        with self._lock:
            row = self._db.execute("SELECT v FROM kv WHERE ns=? AND k=?", (ns, key)).fetchone()
        return json.loads(row[0]) if row else None

    def put(self, ns: str, key: str, value: Any) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO kv (ns, k, v) VALUES (?, ?, ?)",
                (ns, key, json.dumps(value)),
            )
            self._db.commit()

    def put_first(self, ns: str, key: str, value: Any) -> tuple[Any, bool]:
        """Save value only if the key is new. Returns (stored value, was_new)."""
        with self._lock:
            cur = self._db.execute(
                "INSERT OR IGNORE INTO kv (ns, k, v) VALUES (?, ?, ?)",
                (ns, key, json.dumps(value)),
            )
            self._db.commit()
            if cur.rowcount == 1:
                return value, True
            row = self._db.execute("SELECT v FROM kv WHERE ns=? AND k=?", (ns, key)).fetchone()
        return json.loads(row[0]), False

    def all(self, ns: str) -> dict[str, Any]:
        with self._lock:
            rows = self._db.execute("SELECT k, v FROM kv WHERE ns=?", (ns,)).fetchall()
        return {k: json.loads(v) for k, v in rows}
