CREATE TABLE gateway_sessions(id TEXT PRIMARY KEY, project TEXT NOT NULL, run_id TEXT NOT NULL REFERENCES runs(id), case_id TEXT NOT NULL, repetition INTEGER NOT NULL, token_sha TEXT NOT NULL, expires REAL NOT NULL, status TEXT NOT NULL, complete INTEGER NOT NULL DEFAULT 0, seal_sha TEXT);
CREATE TABLE gateway_events(session_id TEXT NOT NULL REFERENCES gateway_sessions(id), ordinal INTEGER NOT NULL, body TEXT NOT NULL, sha256 TEXT NOT NULL, PRIMARY KEY(session_id,ordinal));
CREATE INDEX gateway_run ON gateway_sessions(run_id);
