"""SQLite-backed project, stage, checkpoint and event persistence."""

from __future__ import annotations

import fcntl
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel

from videoforge.models import SceneManifest, ScriptDocument

_MODEL_TYPES = {"ScriptDocument": ScriptDocument, "SceneManifest": SceneManifest}


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _encode(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return {
            "__videoforge_model__": value.__class__.__name__,
            "data": value.model_dump(mode="json"),
        }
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
                CREATE TABLE IF NOT EXISTS render_scenes (
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    scene_id TEXT NOT NULL,
                    input_hash TEXT NOT NULL,
                    renderer_hash TEXT NOT NULL,
                    status TEXT NOT NULL,
                    attempt INTEGER NOT NULL DEFAULT 0,
                    started_at TEXT,
                    finished_at TEXT,
                    error TEXT,
                    output_json TEXT,
                    PRIMARY KEY (project_id, scene_id)
                );
                CREATE TABLE IF NOT EXISTS rendered_frames (
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    scene_id TEXT NOT NULL,
                    input_hash TEXT NOT NULL,
                    frame_index INTEGER NOT NULL,
                    output_path TEXT NOT NULL,
                    sha256 TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    PRIMARY KEY (project_id, scene_id, input_hash, frame_index)
                );
                CREATE TABLE IF NOT EXISTS compositions (
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    job_id TEXT NOT NULL,
                    input_hash TEXT NOT NULL,
                    status TEXT NOT NULL,
                    config_json TEXT NOT NULL,
                    inputs_json TEXT NOT NULL,
                    output_path TEXT NOT NULL,
                    started_at TEXT,
                    finished_at TEXT,
                    output_json TEXT,
                    error TEXT,
                    PRIMARY KEY(project_id, job_id)
                );
                CREATE TABLE IF NOT EXISTS assets (
                    asset_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    asset_type TEXT NOT NULL,
                    scene_id TEXT,
                    file_path TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    file_size INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    provider TEXT,
                    model TEXT,
                    request_hash TEXT NOT NULL,
                    generation_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    duration_seconds REAL,
                    created_at TEXT NOT NULL,
                    UNIQUE(project_id, request_hash)
                );
                CREATE INDEX IF NOT EXISTS idx_assets_project ON assets(project_id, asset_type);
                CREATE TABLE IF NOT EXISTS asset_jobs (
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    request_hash TEXT NOT NULL,
                    provider TEXT NOT NULL,
                    model TEXT,
                    request_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    retry_count INTEGER NOT NULL DEFAULT 0,
                    started_at TEXT,
                    finished_at TEXT,
                    asset_id TEXT,
                    error TEXT,
                    PRIMARY KEY(project_id, request_hash)
                );
                CREATE TABLE IF NOT EXISTS evaluations (
                    evaluation_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    input_hash TEXT NOT NULL,
                    status TEXT NOT NULL,
                    score INTEGER NOT NULL,
                    result_json TEXT NOT NULL,
                    started_at TEXT NOT NULL,
                    finished_at TEXT
                );
                CREATE TABLE IF NOT EXISTS repair_attempts (
                    repair_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL REFERENCES projects(project_id),
                    evaluation_id TEXT NOT NULL,
                    failure_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    scene_id TEXT,
                    asset_id TEXT,
                    status TEXT NOT NULL,
                    attempt INTEGER NOT NULL,
                    previous_hash TEXT,
                    current_hash TEXT,
                    reason TEXT NOT NULL,
                    error TEXT,
                    started_at TEXT NOT NULL,
                    finished_at TEXT
                );
                CREATE INDEX IF NOT EXISTS idx_evaluation_project ON evaluations(project_id, started_at);
                CREATE INDEX IF NOT EXISTS idx_repairs_project ON repair_attempts(project_id, started_at);
                CREATE INDEX IF NOT EXISTS idx_composition_project
                    ON compositions(project_id, started_at);
                CREATE INDEX IF NOT EXISTS idx_events_project ON events(project_id, event_id);
            """)

    @staticmethod
    def _event(
        db: sqlite3.Connection,
        project_id: str,
        run_id: str | None,
        stage: str | None,
        event_type: str,
        payload: dict[str, Any] | None = None,
    ) -> None:
        db.execute(
            "INSERT INTO events("
            "project_id,run_id,stage_name,event_type,payload_json,created_at"
            ") VALUES(?,?,?,?,?,?)",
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
            db.execute(
                "INSERT INTO projects VALUES(?,?,?,?,?,?)",
                (project_id, str(project_dir), prompt, "created", now, now),
            )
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
            db.execute(
                "INSERT INTO runs VALUES(?,?,?,?,?)",
                (run_id, project_id, "running", now, None),
            )
            db.execute(
                "UPDATE projects SET status='running',updated_at=? WHERE project_id=?",
                (now, project_id),
            )
            self._event(db, project_id, run_id, None, "run.started")
        return run_id

    def finish_run(self, project_id: str, run_id: str, status: str) -> None:
        now = _now()
        with self._transaction() as db:
            db.execute(
                "UPDATE runs SET status=?,finished_at=? WHERE run_id=?",
                (status, now, run_id),
            )
            db.execute(
                "UPDATE projects SET status=?,updated_at=? WHERE project_id=?",
                (status, now, project_id),
            )
            self._event(db, project_id, run_id, None, f"run.{status}")

    def recover_interrupted(self, project_id: str) -> int:
        """A process that died while a stage was running leaves it safe to retry."""
        with self._transaction() as db:
            rows = db.execute(
                "SELECT stage_name FROM stages WHERE project_id=? AND status='running'",
                (project_id,),
            ).fetchall()
            for row in rows:
                db.execute(
                    "UPDATE stages SET status='pending',run_id=NULL,"
                    "error='Recovered after interrupted process' "
                    "WHERE project_id=? AND stage_name=?",
                    (project_id, row["stage_name"]),
                )
                self._event(db, project_id, None, row["stage_name"], "stage.recovered")
            render_rows = db.execute(
                "SELECT scene_id FROM render_scenes WHERE project_id=? AND status='running'",
                (project_id,),
            ).fetchall()
            for row in render_rows:
                db.execute(
                    "UPDATE render_scenes SET status='pending',error=? "
                    "WHERE project_id=? AND scene_id=?",
                    ("Recovered after interrupted process", project_id, row["scene_id"]),
                )
                self._event(db, project_id, None, row["scene_id"], "scene.recovered")
            composition_rows = db.execute(
                "SELECT job_id FROM compositions WHERE project_id=? AND status='running'",
                (project_id,),
            ).fetchall()
            for row in composition_rows:
                db.execute(
                    "UPDATE compositions SET status='pending',error=? WHERE project_id=? AND job_id=?",
                    ("Recovered after interrupted process", project_id, row["job_id"]),
                )
                self._event(
                    db,
                    project_id,
                    None,
                    "composition",
                    "composition.recovered",
                    {"job_id": row["job_id"]},
                )
            asset_rows = db.execute(
                "SELECT request_hash FROM asset_jobs WHERE project_id=? AND status='running'",
                (project_id,),
            ).fetchall()
            for row in asset_rows:
                db.execute(
                    "UPDATE asset_jobs SET status='pending',error=? WHERE project_id=? AND request_hash=?",
                    ("Recovered after interrupted process", project_id, row["request_hash"]),
                )
                self._event(
                    db,
                    project_id,
                    None,
                    "assets",
                    "asset.recovered",
                    {"request_hash": row["request_hash"]},
                )
            evaluation_rows = db.execute(
                "SELECT evaluation_id FROM evaluations WHERE project_id=? AND status='running'",
                (project_id,),
            ).fetchall()
            for row in evaluation_rows:
                db.execute(
                    "UPDATE evaluations SET status='pending' WHERE evaluation_id=?",
                    (row["evaluation_id"],),
                )
                self._event(
                    db,
                    project_id,
                    None,
                    "evaluation",
                    "evaluation.recovered",
                    {"evaluation_id": row["evaluation_id"]},
                )
            repair_rows = db.execute(
                "SELECT repair_id FROM repair_attempts WHERE project_id=? AND status='running'",
                (project_id,),
            ).fetchall()
            for row in repair_rows:
                db.execute(
                    "UPDATE repair_attempts SET status='pending',error=? WHERE repair_id=?",
                    ("Recovered after interrupted process", row["repair_id"]),
                )
                self._event(
                    db,
                    project_id,
                    None,
                    "repair",
                    "repair.recovered",
                    {"repair_id": row["repair_id"]},
                )
            db.execute(
                "UPDATE runs SET status='interrupted',finished_at=? "
                "WHERE project_id=? AND status='running'",
                (_now(), project_id),
            )
        return (
            len(rows)
            + len(render_rows)
            + len(composition_rows)
            + len(asset_rows)
            + len(evaluation_rows)
            + len(repair_rows)
        )

    def asset(self, project_id: str, asset_id: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM assets WHERE project_id=? AND asset_id=?", (project_id, asset_id)
            ).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["generation"] = loads(item.pop("generation_json"))
        return item

    def assets(self, project_id: str, asset_type: str | None = None) -> list[dict[str, Any]]:
        self.project(project_id)
        with self._connect() as db:
            if asset_type:
                rows = db.execute(
                    "SELECT * FROM assets WHERE project_id=? AND asset_type=? ORDER BY created_at",
                    (project_id, asset_type),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM assets WHERE project_id=? ORDER BY created_at", (project_id,)
                ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["generation"] = loads(item.pop("generation_json"))
            result.append(item)
        return result

    def cached_asset(self, project_id: str, request_hash: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM assets WHERE project_id=? AND request_hash=? AND status='completed'",
                (project_id, request_hash),
            ).fetchone()
        if row is None:
            return None
        item = dict(row)
        item["generation"] = loads(item.pop("generation_json"))
        return item

    def record_asset_cached(self, project_id: str, asset_id: str, request_hash: str) -> None:
        with self._transaction() as db:
            self._event(
                db,
                project_id,
                None,
                "assets",
                "asset.cached",
                {"asset_id": asset_id, "request_hash": request_hash},
            )

    def begin_asset_job(
        self,
        project_id: str,
        request_hash: str,
        provider: str,
        model: str | None,
        request: dict[str, Any],
    ) -> int:
        with self._transaction() as db:
            row = db.execute(
                "SELECT retry_count FROM asset_jobs WHERE project_id=? AND request_hash=?",
                (project_id, request_hash),
            ).fetchone()
            attempt = (row["retry_count"] if row else 0) + 1
            db.execute(
                """INSERT INTO asset_jobs(project_id,request_hash,provider,model,request_json,
                   status,retry_count,started_at,finished_at,asset_id,error)
                   VALUES(?,?,?,?,?,'running',?,?,NULL,NULL,NULL)
                   ON CONFLICT(project_id,request_hash) DO UPDATE SET status='running',
                   retry_count=excluded.retry_count,started_at=excluded.started_at,
                   finished_at=NULL,error=NULL""",
                (project_id, request_hash, provider, model, dumps(request), attempt, _now()),
            )
            self._event(
                db,
                project_id,
                None,
                "assets",
                "asset.started",
                {
                    "provider": provider,
                    "model": model,
                    "request_hash": request_hash,
                    "retry_count": attempt,
                },
            )
            return attempt

    def complete_asset_job(self, project_id: str, request_hash: str, asset: dict[str, Any]) -> None:
        now = _now()
        with self._transaction() as db:
            db.execute(
                """INSERT INTO assets(asset_id,project_id,asset_type,scene_id,file_path,mime_type,
                   file_size,sha256,provider,model,request_hash,generation_json,status,
                   duration_seconds,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(project_id,request_hash) DO UPDATE SET asset_id=excluded.asset_id,
                   asset_type=excluded.asset_type,scene_id=excluded.scene_id,
                   file_path=excluded.file_path,mime_type=excluded.mime_type,
                   file_size=excluded.file_size,sha256=excluded.sha256,provider=excluded.provider,
                   model=excluded.model,generation_json=excluded.generation_json,status='completed',
                   duration_seconds=excluded.duration_seconds,created_at=excluded.created_at""",
                (
                    asset["asset_id"],
                    project_id,
                    asset["asset_type"],
                    asset.get("scene_id"),
                    asset["file_path"],
                    asset["mime_type"],
                    asset["file_size"],
                    asset["sha256"],
                    asset.get("provider"),
                    asset.get("model"),
                    request_hash,
                    dumps(asset.get("generation", {})),
                    "completed",
                    asset.get("duration_seconds"),
                    now,
                ),
            )
            db.execute(
                "UPDATE asset_jobs SET status='completed',finished_at=?,asset_id=?,error=NULL "
                "WHERE project_id=? AND request_hash=?",
                (now, asset["asset_id"], project_id, request_hash),
            )
            self._event(
                db,
                project_id,
                None,
                "assets",
                "asset.completed",
                {
                    "asset_id": asset["asset_id"],
                    "asset_type": asset["asset_type"],
                    "path": asset["file_path"],
                    "sha256": asset["sha256"],
                },
            )

    def fail_asset_job(self, project_id: str, request_hash: str, error: str) -> None:
        with self._transaction() as db:
            db.execute(
                "UPDATE asset_jobs SET status='failed',finished_at=?,error=? "
                "WHERE project_id=? AND request_hash=?",
                (_now(), error, project_id, request_hash),
            )
            self._event(
                db,
                project_id,
                None,
                "assets",
                "asset.failed",
                {"request_hash": request_hash, "error": error},
            )

    def begin_composition(
        self,
        project_id: str,
        job_id: str,
        input_hash: str,
        config: dict[str, Any],
        inputs: list[dict[str, Any]],
        output_path: str,
        resume: bool = False,
    ) -> None:
        now = _now()
        with self._transaction() as db:
            existing = db.execute(
                "SELECT status,input_hash,output_json FROM compositions WHERE project_id=? AND job_id=?",
                (project_id, job_id),
            ).fetchone()
            if (
                existing
                and existing["input_hash"] == input_hash
                and resume
                and existing["status"] == "completed"
            ):
                return
            db.execute(
                """INSERT INTO compositions(project_id,job_id,input_hash,status,config_json,
                   inputs_json,output_path,started_at,finished_at,output_json,error)
                   VALUES(?,?,?,'running',?,?,?, ?,NULL,NULL,NULL)
                   ON CONFLICT(project_id,job_id) DO UPDATE SET input_hash=excluded.input_hash,
                   status='running',config_json=excluded.config_json,inputs_json=excluded.inputs_json,
                   output_path=excluded.output_path,started_at=excluded.started_at,
                   finished_at=NULL,output_json=NULL,error=NULL""",
                (project_id, job_id, input_hash, dumps(config), dumps(inputs), output_path, now),
            )
            self._event(
                db,
                project_id,
                None,
                "composition",
                "composition.started",
                {"job_id": job_id, "input_hash": input_hash, "inputs": inputs},
            )

    def finish_composition(self, project_id: str, job_id: str, output: dict[str, Any]) -> None:
        with self._transaction() as db:
            db.execute(
                "UPDATE compositions SET status='completed',finished_at=?,output_json=?,error=NULL "
                "WHERE project_id=? AND job_id=?",
                (_now(), dumps(output), project_id, job_id),
            )
            self._event(
                db,
                project_id,
                None,
                "composition",
                "composition.completed",
                {"job_id": job_id, **output},
            )

    def fail_composition(self, project_id: str, job_id: str, error: str) -> None:
        with self._transaction() as db:
            db.execute(
                "UPDATE compositions SET status='failed',finished_at=?,error=? "
                "WHERE project_id=? AND job_id=?",
                (_now(), error, project_id, job_id),
            )
            self._event(
                db,
                project_id,
                None,
                "composition",
                "composition.failed",
                {"job_id": job_id, "error": error},
            )

    def composition(self, project_id: str, job_id: str = "default") -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM compositions WHERE project_id=? AND job_id=?", (project_id, job_id)
            ).fetchone()
        if not row:
            return None
        result = dict(row)
        result["config"] = loads(result.pop("config_json"))
        result["inputs"] = loads(result.pop("inputs_json"))
        output_json = result.pop("output_json")
        result["output"] = loads(output_json) if output_json else None
        return result

    def checkpoint(self, project_id: str, stage: str, input_hash: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT input_hash,state_json FROM checkpoints WHERE project_id=? AND stage_name=?",
                (project_id, stage),
            ).fetchone()
        if row is None or row["input_hash"] != input_hash:
            return None
        return loads(row["state_json"])

    def record_stage_cached(
        self,
        project_id: str,
        run_id: str,
        stage: str,
        input_hash: str,
    ) -> None:
        with self._transaction() as db:
            self._event(db, project_id, run_id, stage, "stage.cached", {"input_hash": input_hash})

    def begin_stage(self, project_id: str, run_id: str, stage: str, input_hash: str) -> None:
        now = _now()
        with self._transaction() as db:
            row = db.execute(
                "SELECT status,attempt FROM stages WHERE project_id=? AND stage_name=?",
                (project_id, stage),
            ).fetchone()
            attempt = (row["attempt"] if row else 0) + 1
            db.execute(
                """INSERT INTO stages(
                    project_id,stage_name,status,input_hash,attempt,run_id,
                    started_at,finished_at,error
                ) VALUES(?,?,?,?,?,?,?,NULL,NULL)
                ON CONFLICT(project_id,stage_name) DO UPDATE SET
                    status='running',input_hash=excluded.input_hash,
                    attempt=excluded.attempt,run_id=excluded.run_id,
                    started_at=excluded.started_at,finished_at=NULL,error=NULL""",
                (project_id, stage, "running", input_hash, attempt, run_id, now),
            )
            self._event(
                db,
                project_id,
                run_id,
                stage,
                "stage.started",
                {"attempt": attempt, "input_hash": input_hash},
            )

    def complete_stage(
        self, project_id: str, run_id: str, stage: str, input_hash: str, state: dict[str, Any]
    ) -> None:
        now = _now()
        with self._transaction() as db:
            db.execute(
                """INSERT INTO checkpoints VALUES(?,?,?,?,?)
                ON CONFLICT(project_id,stage_name) DO UPDATE SET
                    input_hash=excluded.input_hash,state_json=excluded.state_json,
                    created_at=excluded.created_at""",
                (project_id, stage, input_hash, dumps(state), now),
            )
            db.execute(
                "UPDATE stages SET status='completed',finished_at=?,error=NULL "
                "WHERE project_id=? AND stage_name=?",
                (now, project_id, stage),
            )
            self._event(db, project_id, run_id, stage, "stage.completed", {"checkpointed": True})

    def fail_stage(self, project_id: str, run_id: str, stage: str, error: str) -> None:
        with self._transaction() as db:
            db.execute(
                "UPDATE stages SET status='failed',finished_at=?,error=? "
                "WHERE project_id=? AND stage_name=?",
                (_now(), error, project_id, stage),
            )
            self._event(db, project_id, run_id, stage, "stage.failed", {"error": error})

    def block_stage(self, project_id: str, run_id: str, stage: str, reason: str) -> None:
        """Persist an explicit prerequisite or approval blocker."""
        with self._transaction() as db:
            db.execute(
                "UPDATE stages SET status='blocked',finished_at=?,error=? "
                "WHERE project_id=? AND stage_name=?",
                (_now(), reason, project_id, stage),
            )
            self._event(db, project_id, run_id, stage, "stage.blocked", {"reason": reason})

    def begin_render_scene(
        self,
        project_id: str,
        run_id: str,
        scene_id: str,
        input_hash: str,
        renderer_hash: str,
    ) -> None:
        now = _now()
        with self._transaction() as db:
            row = db.execute(
                "SELECT input_hash,attempt FROM render_scenes WHERE project_id=? AND scene_id=?",
                (project_id, scene_id),
            ).fetchone()
            attempt = (row["attempt"] if row else 0) + 1
            db.execute(
                """INSERT INTO render_scenes(
                    project_id,scene_id,input_hash,renderer_hash,status,attempt,
                    started_at,finished_at,error,output_json
                ) VALUES(?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(project_id,scene_id) DO UPDATE SET
                    input_hash=excluded.input_hash,renderer_hash=excluded.renderer_hash,
                    status='running',attempt=excluded.attempt,started_at=excluded.started_at,
                    finished_at=NULL,error=NULL,output_json=NULL""",
                (
                    project_id,
                    scene_id,
                    input_hash,
                    renderer_hash,
                    "running",
                    attempt,
                    now,
                    None,
                    None,
                    None,
                ),
            )
            self._event(
                db,
                project_id,
                run_id,
                scene_id,
                "scene.started",
                {"attempt": attempt, "input_hash": input_hash, "renderer_hash": renderer_hash},
            )

    def rendered_frames(
        self,
        project_id: str,
        scene_id: str,
        input_hash: str,
    ) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT frame_index,output_path,sha256 FROM rendered_frames "
                "WHERE project_id=? AND scene_id=? AND input_hash=? ORDER BY frame_index",
                (project_id, scene_id, input_hash),
            ).fetchall()
        return [dict(row) for row in rows]

    def record_rendered_frame(
        self,
        project_id: str,
        scene_id: str,
        input_hash: str,
        frame_index: int,
        output_path: str,
        sha256: str,
    ) -> None:
        with self._transaction() as db:
            current = db.execute(
                "SELECT input_hash,status FROM render_scenes WHERE project_id=? AND scene_id=?",
                (project_id, scene_id),
            ).fetchone()
            if not current or current["input_hash"] != input_hash or current["status"] != "running":
                raise RuntimeError(f"Scene render is not active: {scene_id}")
            db.execute(
                """INSERT INTO rendered_frames(
                    project_id,scene_id,input_hash,frame_index,output_path,sha256,created_at
                ) VALUES(?,?,?,?,?,?,?)
                ON CONFLICT(project_id,scene_id,input_hash,frame_index) DO UPDATE SET
                    output_path=excluded.output_path,sha256=excluded.sha256,
                    created_at=excluded.created_at""",
                (project_id, scene_id, input_hash, frame_index, output_path, sha256, _now()),
            )

    def complete_render_scene(
        self,
        project_id: str,
        run_id: str,
        scene_id: str,
        input_hash: str,
        output: dict[str, Any],
    ) -> None:
        with self._transaction() as db:
            db.execute(
                "UPDATE render_scenes SET status='completed',finished_at=?,error=NULL,"
                "output_json=? WHERE project_id=? AND scene_id=? AND input_hash=?",
                (_now(), dumps(output), project_id, scene_id, input_hash),
            )
            self._event(db, project_id, run_id, scene_id, "scene.completed", output)

    def fail_render_scene(
        self,
        project_id: str,
        run_id: str,
        scene_id: str,
        error: str,
    ) -> None:
        with self._transaction() as db:
            db.execute(
                "UPDATE render_scenes SET status='failed',finished_at=?,error=? "
                "WHERE project_id=? AND scene_id=?",
                (_now(), error, project_id, scene_id),
            )
            self._event(db, project_id, run_id, scene_id, "scene.failed", {"error": error})

    def cached_evaluation(self, project_id: str, input_hash: str) -> dict[str, Any] | None:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM evaluations WHERE project_id=? AND input_hash=? AND status IN ('pass','warning','needs_repair','failed') ORDER BY started_at DESC LIMIT 1",
                (project_id, input_hash),
            ).fetchone()
        if not row:
            return None
        result = dict(row)
        result["result"] = loads(result.pop("result_json"))
        return result

    def begin_evaluation(self, evaluation_id: str, project_id: str, input_hash: str) -> None:
        now = _now()
        with self._transaction() as db:
            db.execute(
                "INSERT INTO evaluations(evaluation_id,project_id,input_hash,status,score,result_json,started_at,finished_at) "
                "VALUES(?,?,?,'running',0,'{}',?,NULL)",
                (evaluation_id, project_id, input_hash, now),
            )
            self._event(
                db,
                project_id,
                None,
                "evaluation",
                "evaluation.started",
                {"evaluation_id": evaluation_id, "input_hash": input_hash},
            )

    def finish_evaluation(
        self, evaluation_id: str, project_id: str, status: str, score: int, result: dict[str, Any]
    ) -> None:
        now = _now()
        with self._transaction() as db:
            db.execute(
                "UPDATE evaluations SET input_hash=?,status=?,score=?,result_json=?,finished_at=? WHERE evaluation_id=?",
                (result.get("input_hash"), status, score, dumps(result), now, evaluation_id),
            )
            self._event(
                db,
                project_id,
                None,
                "evaluation",
                "evaluation.completed",
                {"evaluation_id": evaluation_id, "status": status, "score": score},
            )

    def fail_evaluation(self, evaluation_id: str, project_id: str, error: str) -> None:
        with self._transaction() as db:
            db.execute(
                "UPDATE evaluations SET status='failed',finished_at=?,result_json=? WHERE evaluation_id=?",
                (_now(), dumps({"error": error}), evaluation_id),
            )
            self._event(
                db,
                project_id,
                None,
                "evaluation",
                "evaluation.failed",
                {"evaluation_id": evaluation_id, "error": error},
            )

    def begin_repair(
        self,
        repair_id: str,
        project_id: str,
        evaluation_id: str,
        failure_id: str,
        action: str,
        scene_id: str | None,
        asset_id: str | None,
        attempt: int,
        previous_hash: str | None,
        reason: str,
    ) -> None:
        with self._transaction() as db:
            db.execute(
                """INSERT INTO repair_attempts(repair_id,project_id,evaluation_id,failure_id,action,
                   scene_id,asset_id,status,attempt,previous_hash,current_hash,reason,error,started_at,finished_at)
                   VALUES(?,?,?,?,?,?,?,'running',?,?,NULL,?,NULL,?,NULL)""",
                (
                    repair_id,
                    project_id,
                    evaluation_id,
                    failure_id,
                    action,
                    scene_id,
                    asset_id,
                    attempt,
                    previous_hash,
                    reason,
                    _now(),
                ),
            )
            self._event(
                db,
                project_id,
                None,
                "repair",
                "repair.started",
                {
                    "repair_id": repair_id,
                    "failure_id": failure_id,
                    "action": action,
                    "scene_id": scene_id,
                    "attempt": attempt,
                    "reason": reason,
                },
            )

    def finish_repair(
        self,
        repair_id: str,
        project_id: str,
        status: str,
        current_hash: str | None = None,
        error: str | None = None,
    ) -> None:
        with self._transaction() as db:
            db.execute(
                "UPDATE repair_attempts SET status=?,current_hash=?,error=?,finished_at=? WHERE repair_id=?",
                (status, current_hash, error, _now(), repair_id),
            )
            self._event(
                db,
                project_id,
                None,
                "repair",
                f"repair.{status}",
                {"repair_id": repair_id, "current_hash": current_hash, "error": error},
            )

    def repair_attempt_count(
        self, project_id: str, failure_id: str | None = None, scene_id: str | None = None
    ) -> int:
        with self._connect() as db:
            if scene_id:
                row = db.execute(
                    "SELECT COUNT(*) AS count FROM repair_attempts WHERE project_id=? AND scene_id=? AND status!='pending'",
                    (project_id, scene_id),
                ).fetchone()
            else:
                row = db.execute(
                    "SELECT COUNT(*) AS count FROM repair_attempts WHERE project_id=? AND failure_id=? AND status!='pending'",
                    (project_id, failure_id),
                ).fetchone()
        return int(row["count"])

    def pending_repairs(self, project_id: str) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM repair_attempts WHERE project_id=? AND status='pending' ORDER BY started_at",
                (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def resume_repair(self, repair_id: str, project_id: str) -> None:
        with self._transaction() as db:
            db.execute(
                "UPDATE repair_attempts SET status='running',error=NULL WHERE repair_id=? AND status='pending'",
                (repair_id,),
            )
            self._event(db, project_id, None, "repair", "repair.resumed", {"repair_id": repair_id})

    def repairs(self, project_id: str) -> list[dict[str, Any]]:
        self.project(project_id)
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM repair_attempts WHERE project_id=? ORDER BY started_at",
                (project_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def evaluations(self, project_id: str, limit: int = 20) -> list[dict[str, Any]]:
        self.project(project_id)
        with self._connect() as db:
            rows = db.execute(
                "SELECT evaluation_id,input_hash,status,score,started_at,finished_at FROM evaluations "
                "WHERE project_id=? ORDER BY started_at DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    def status(self, project_id: str) -> dict[str, Any]:
        self.project(project_id)
        with self._connect() as db:
            stages = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM stages WHERE project_id=? ORDER BY rowid",
                    (project_id,),
                )
            ]
            render_scenes = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM render_scenes WHERE project_id=? ORDER BY rowid",
                    (project_id,),
                )
            ]
            compositions = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM compositions WHERE project_id=? ORDER BY started_at DESC",
                    (project_id,),
                )
            ]
            asset_jobs = [
                dict(r)
                for r in db.execute(
                    "SELECT project_id,request_hash,provider,model,status,retry_count,started_at,finished_at,asset_id,error "
                    "FROM asset_jobs WHERE project_id=? ORDER BY started_at",
                    (project_id,),
                )
            ]
            evaluations = [
                dict(r)
                for r in db.execute(
                    "SELECT evaluation_id,status,score,started_at,finished_at FROM evaluations WHERE project_id=? ORDER BY started_at DESC",
                    (project_id,),
                )
            ]
            repairs = [
                dict(r)
                for r in db.execute(
                    "SELECT repair_id,failure_id,action,status,attempt,error FROM repair_attempts WHERE project_id=? ORDER BY started_at DESC",
                    (project_id,),
                )
            ]
            events = [
                dict(r)
                for r in db.execute(
                    "SELECT * FROM events WHERE project_id=? ORDER BY event_id DESC LIMIT 20",
                    (project_id,),
                )
            ]
        return {
            "project": self.project(project_id),
            "stages": stages,
            "render_scenes": render_scenes,
            "compositions": compositions,
            "asset_jobs": asset_jobs,
            "evaluations": evaluations,
            "repairs": repairs,
            "recent_events": list(reversed(events)),
        }

    def events(self, project_id: str, limit: int = 100) -> list[dict[str, Any]]:
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM events WHERE project_id=? ORDER BY event_id DESC LIMIT ?",
                (project_id, limit),
            ).fetchall()
        return [dict(r) for r in reversed(rows)]
