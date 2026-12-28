"""SQLite-backed project, stage, checkpoint and event persistence."""
from __future__ import annotations

import json
import sqlite3
import fcntl
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

from pydantic import BaseModel

from videoforge.models import SceneManifest, ScriptDocument

_MODEL_TYPES = {"ScriptDocument": ScriptDocument, "SceneManifest": SceneManifest}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _encode(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return {"__videoforge_model__": value.__class__.__name__, "data": value.model_dump(mode="json")}
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _encode(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_encode(v) for v in value]
    return value


def _decode(value: Any) -> Any:
    if isinstance(value, list):
        return [_decode(v) for v in value]
    if isinstance(value, dict):
        model_name = value.get("__videoforge_model__")
        if model_name:
            model = _MODEL_TYPES.get(model_name)
            if model is None:
                raise ValueError(f"Unknown persisted model type: {model_name}")
            return model.model_validate(_decode(value["data"]))
        return {k: _decode(v) for k, v in value.items()}
    return value


def dumps(value: Any) -> str:
    return json.dumps(_encode(value), sort_keys=True, separators=(",", ":"))


def loads(value: str) -> Any:
    return _decode(json.loads(value))


class ProjectStore:
    """Small SQLite store. Every state transition and its event share one transaction."""

    def __init__(self, database: str | Path):
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        self._initialise()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.database, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        db.execute("PRAGMA busy_timeout = 30000")
        return db

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _initialise(self) -> None:
        with self._connect() as db:
            db.execute("PRAGMA journal_mode = WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS projects (
                    project_id TEXT PRIMARY KEY,
                    project_dir TEXT NOT NULL,
                    prompt TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'created',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    status TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT
                );
                CREATE TABLE IF NOT EXISTS stages (
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    stage_name TEXT NOT NULL,
                    status TEXT NOT NULL,
                    input_hash TEXT,
                    attempt INTEGER NOT NULL DEFAULT 0,
                    run_id TEXT,
                    started_at TEXT,
                    finished_at TEXT,
                    error TEXT,
                    PRIMARY KEY (project_id, stage_name)
                );
                CREATE TABLE IF NOT EXISTS checkpoints (
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    stage_name TEXT NOT NULL,
                    input_hash TEXT NOT NULL,
                    state_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (project_id, stage_name)
                );
                CREATE TABLE IF NOT EXISTS events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    run_id TEXT,
                    stage_name TEXT,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_project ON events(project_id, event_id);
            """)

    @staticmethod
    def _event(db: sqlite3.Connection, project_id: str, run_id: str | None,
               stage: str | None, event_type: str, payload: dict[str, Any] | None = None) -> None:
        db.execute(
            "INSERT INTO events(project_id,run_id,stage_name,event_type,payload_json,created_at) VALUES(?,?,?,?,?,?)",
            (project_id, run_id, stage, event_type, dumps(payload or {}), _now()),
        )


    @contextmanager
    def project_lock(self, project_id: str) -> Iterator[None]:
        """Prevent two local processes from mutating one project at the same time."""
        self.project(project_id)  # Validate the ID before deriving a lock path.
        lock_dir = self.database.parent / "locks"
        lock_dir.mkdir(parents=True, exist_ok=True)
        import hashlib
        lock_name = hashlib.sha256(project_id.encode("utf-8")).hexdigest() + ".lock"
        with (lock_dir / lock_name).open("a+") as handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError(f"Project is already running: {project_id}") from exc
            try:
                yield
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)

    def create_project(self, project_id: str, project_dir: Path, prompt: str) -> None:
        now = _now()
        with self._transaction() as db:
            db.execute("INSERT INTO projects VALUES(?,?,?,?,?,?)",
                       (project_id, str(project_dir), prompt, "created", now, now))
            self._event(db, project_id, None, None, "project.created", {"prompt": prompt})

    def project(self, project_id: str) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute("SELECT * FROM projects WHERE project_id=?", (project_id,)).fetchone()
        if row is None:
            raise KeyError(f"Unknown project: {project_id}")
        return dict(row)

    def start_run(self, project_id: str) -> str:
        run_id, now = uuid4().hex, _now()
        with self._transaction() as db:
            db.execute("INSERT INTO runs VALUES(?,?,?,?,?)", (run_id, project_id, "running", now, None))
            db.execute("UPDATE projects SET status='running',updated_at=? WHERE project_id=?", (now, project_id))
            self._event(db, project_id, run_id, None, "run.started")
        return run_id

    def finish_run(self, project_id: str, run_id: str, status: str) -> None:
        now = _now()
        with self._transaction() as db:
            db.execute("UPDATE runs SET status=?,finished_at=? WHERE run_id=?", (status, now, run_id))
            db.execute("UPDATE projects SET status=?,updated_at=? WHERE project_id=?", (status, now, project_id))
            self._event(db, project_id, run_id, None, f"run.{status}")

    def recover_interrupted(self, project_id: str) -> int:
        """A process that died while a stage was running leaves it safe to retry."""
        with self._transaction() as db:
            rows = db.execute("SELECT stage_name FROM stages WHERE project_id=? AND status='running'", (project_id,)).fetchall()
            for row in rows:
                db.execute("UPDATE stages SET status='pending',run_id=NULL,error='Recovered after interrupted process' WHERE project_id=? AND stage_name=?",
                           (project_id, row["stage_name"]))
                self._event(db, project_id, None, row["stage_name"], "stage.recovered")
            db.execute("UPDATE runs SET status='interrupted',finished_at=? WHERE project_id=? AND status='running'",
                       (_now(), project_id))
        return len(rows)

    def checkpoint(self, project_id: str, stage: str, input_hash: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute("SELECT input_hash,state_json FROM checkpoints WHERE project_id=? AND stage_name=?",
                             (project_id, stage)).fetchone()
        if row is None or row["input_hash"] != input_hash:
            return None
        return loads(row["state_json"])

    def record_stage_cached(self, project_id: str, run_id: str, stage: str, input_hash: str) -> None:
        with self._transaction() as db:
            self._event(db, project_id, run_id, stage, "stage.cached", {"input_hash": input_hash})

    def begin_stage(self, project_id: str, run_id: str, stage: str, input_hash: str) -> None:
        now = _now()
        with self._transaction() as db:
            row = db.execute("SELECT status,attempt FROM stages WHERE project_id=? AND stage_name=?",
                             (project_id, stage)).fetchone()
            attempt = (row["attempt"] if row else 0) + 1
            db.execute("""INSERT INTO stages(project_id,stage_name,status,input_hash,attempt,run_id,started_at,finished_at,error)
                VALUES(?,?,?,?,?,?,?,NULL,NULL) ON CONFLICT(project_id,stage_name) DO UPDATE SET
                status='running',input_hash=excluded.input_hash,attempt=excluded.attempt,
                run_id=excluded.run_id,started_at=excluded.started_at,finished_at=NULL,error=NULL""",
                (project_id, stage, "running", input_hash, attempt, run_id, now))
            self._event(db, project_id, run_id, stage, "stage.started", {"attempt": attempt, "input_hash": input_hash})

    def complete_stage(self, project_id: str, run_id: str, stage: str,
                       input_hash: str, state: dict[str, Any]) -> None:
        now = _now()
        with self._transaction() as db:
            db.execute("""INSERT INTO checkpoints VALUES(?,?,?,?,?) ON CONFLICT(project_id,stage_name)
                DO UPDATE SET input_hash=excluded.input_hash,state_json=excluded.state_json,created_at=excluded.created_at""",
                (project_id, stage, input_hash, dumps(state), now))
            db.execute("UPDATE stages SET status='completed',finished_at=?,error=NULL WHERE project_id=? AND stage_name=?",
                       (now, project_id, stage))
            self._event(db, project_id, run_id, stage, "stage.completed", {"checkpointed": True})

    def fail_stage(self, project_id: str, run_id: str, stage: str, error: str) -> None:
        with self._transaction() as db:
            db.execute("UPDATE stages SET status='failed',finished_at=?,error=? WHERE project_id=? AND stage_name=?",
                       (_now(), error, project_id, stage))
            self._event(db, project_id, run_id, stage, "stage.failed", {"error": error})


    def block_stage(self, project_id: str, run_id: str, stage: str, reason: str) -> None:
        """Persist an explicit prerequisite or approval blocker."""
        with self._transaction() as db:
            db.execute("UPDATE stages SET status='blocked',finished_at=?,error=? WHERE project_id=? AND stage_name=?",
                       (_now(), reason, project_id, stage))
            self._event(db, project_id, run_id, stage, "stage.blocked", {"reason": reason})

    def status(self, project_id: str) -> dict[str, Any]:
        self.project(project_id)
        with self._connect() as db:
            stages = [dict(r) for r in db.execute("SELECT * FROM stages WHERE project_id=? ORDER BY rowid", (project_id,))]
            events = [dict(r) for r in db.execute("SELECT * FROM events WHERE project_id=? ORDER BY event_id DESC LIMIT 20", (project_id,))]
        return {"project": self.project(project_id), "stages": stages, "recent_events": list(reversed(events))}

    def events(self, project_id: str, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute("SELECT * FROM events WHERE project_id=? ORDER BY event_id DESC LIMIT ?", (project_id, limit)).fetchall()
        return [dict(r) for r in reversed(rows)]
