import sqlite3


def initialise_schema(db: sqlite3.Connection) -> None:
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
