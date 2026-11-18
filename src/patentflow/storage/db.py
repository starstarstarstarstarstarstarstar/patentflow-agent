"""SQLite persistence: run snapshots (for recovery) plus an append-only stage event log."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

from patentflow.schemas import ResearchRun, StageEvent, utcnow


class RunStore:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL") if str(path) != ":memory:" else None
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS runs (
              run_id TEXT PRIMARY KEY,
              status TEXT NOT NULL,
              question TEXT NOT NULL,
              provider TEXT,
              is_offline_fixture INTEGER,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              run_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS stage_events (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              run_id TEXT NOT NULL REFERENCES runs(run_id),
              stage TEXT NOT NULL,
              status TEXT NOT NULL,
              attempt INTEGER NOT NULL,
              message TEXT,
              duration_ms INTEGER,
              at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS ix_events_run ON stage_events(run_id);
            """
        )

    def save(self, run: ResearchRun) -> None:
        run.updated_at = utcnow()
        with self._lock:
            self.db.execute(
                """INSERT INTO runs VALUES (?,?,?,?,?,?,?,?)
                   ON CONFLICT(run_id) DO UPDATE SET status=excluded.status,
                   provider=excluded.provider, is_offline_fixture=excluded.is_offline_fixture,
                   updated_at=excluded.updated_at, run_json=excluded.run_json""",
                (
                    run.run_id,
                    run.status.value,
                    run.request.question,
                    run.provider,
                    int(run.is_offline_fixture),
                    run.created_at.isoformat(),
                    run.updated_at.isoformat(),
                    run.model_dump_json(),
                ),
            )
            self.db.commit()

    def log_event(self, run_id: str, ev: StageEvent) -> None:
        with self._lock:
            self.db.execute(
                "INSERT INTO stage_events (run_id, stage, status, attempt, message, duration_ms, at)"
                " VALUES (?,?,?,?,?,?,?)",
                (
                    run_id,
                    ev.stage.value,
                    ev.status,
                    ev.attempt,
                    ev.message,
                    ev.duration_ms,
                    ev.at.isoformat(),
                ),
            )
            self.db.commit()

    def get(self, run_id: str) -> ResearchRun | None:
        row = self.db.execute("SELECT run_json FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        return ResearchRun.model_validate_json(row[0]) if row else None

    def list(self, limit: int = 50) -> list[dict]:
        rows = self.db.execute(
            "SELECT run_id, status, question, provider, is_offline_fixture, created_at, updated_at"
            " FROM runs ORDER BY created_at DESC LIMIT ?",
            (limit,),
        ).fetchall()
        keys = [
            "run_id",
            "status",
            "question",
            "provider",
            "is_offline_fixture",
            "created_at",
            "updated_at",
        ]
        return [dict(zip(keys, r)) for r in rows]

    def events(self, run_id: str) -> list[dict]:
        rows = self.db.execute(
            "SELECT stage, status, attempt, message, duration_ms, at FROM stage_events"
            " WHERE run_id = ? ORDER BY id",
            (run_id,),
        ).fetchall()
        keys = ["stage", "status", "attempt", "message", "duration_ms", "at"]
        return [dict(zip(keys, r)) for r in rows]
