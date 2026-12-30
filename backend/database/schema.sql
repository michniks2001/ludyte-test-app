BEGIN IMMEDIATE;

CREATE TABLE IF NOT EXISTS campaigns (
    id TEXT PRIMARY KEY NOT NULL,
    brief_json TEXT NOT NULL,
    prompt TEXT NOT NULL,
    status TEXT NOT NULL,
    monitoring TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    error_json TEXT
);

CREATE TABLE IF NOT EXISTS generations (
    campaign_id TEXT PRIMARY KEY NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    session_id TEXT,
    task_run_id TEXT,
    current_run_id TEXT,
    session_revision INTEGER NOT NULL DEFAULT 0 CHECK (session_revision >= 0),
    child_run_ids_json TEXT NOT NULL DEFAULT '[]',
    task_url TEXT,
    progress_percent INTEGER,
    estimated_wait_seconds INTEGER,
    pending_interaction_json TEXT,
    recovery_metadata_json TEXT
);

CREATE TABLE IF NOT EXISTS video_results (
    campaign_id TEXT PRIMARY KEY NOT NULL REFERENCES campaigns(id) ON DELETE CASCADE,
    result_id TEXT NOT NULL,
    run_id TEXT NOT NULL,
    asset_id TEXT,
    content_type TEXT,
    created_at TEXT NOT NULL
);

PRAGMA user_version = 1;
COMMIT;
