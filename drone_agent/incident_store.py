"""Durable incident records for the HTTP service.

The LangGraph checkpointer (multi_agent.sqlite_checkpointer) keeps each paused workflow, so it can be
resumed after a restart. This store keeps the operator-facing summary (status, proposed actions, trace)
that GET /incidents lists, in the same SQLite file. Both are needed: without the record, the API would
not know which incidents are waiting; without the checkpoint, it could not resume them.
"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from threading import Lock
from typing import Any


class IncidentStore:
    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(path), check_same_thread=False)
        self.lock = Lock()
        self.conn.execute("CREATE TABLE IF NOT EXISTS incident_records ("
                          "incident_id TEXT PRIMARY KEY, record TEXT NOT NULL, "
                          "updated TEXT DEFAULT CURRENT_TIMESTAMP)")
        self.conn.commit()

    def save(self, rec: dict[str, Any]) -> None:
        with self.lock:
            self.conn.execute("INSERT INTO incident_records(incident_id, record) VALUES (?, ?) "
                              "ON CONFLICT(incident_id) DO UPDATE SET record=excluded.record, "
                              "updated=CURRENT_TIMESTAMP", (rec["incident_id"], json.dumps(rec, default=str)))
            self.conn.commit()

    def load_all(self) -> dict[str, dict[str, Any]]:
        with self.lock:
            rows = self.conn.execute("SELECT record FROM incident_records ORDER BY rowid").fetchall()
        return {r["incident_id"]: r for r in (json.loads(x) for (x,) in rows)}

    def clear(self) -> None:
        with self.lock:
            self.conn.execute("DELETE FROM incident_records")
            self.conn.commit()
