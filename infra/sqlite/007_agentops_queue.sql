CREATE TABLE agentops_queue(
    project TEXT NOT NULL,
    request_id TEXT NOT NULL,
    priority INTEGER NOT NULL,
    budget_seconds INTEGER NOT NULL,
    revision TEXT NOT NULL,
    created REAL NOT NULL,
    updated REAL NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('QUEUED','RUNNING','CANCELLED','ERROR','NEEDS_REVIEW')),
    attempt INTEGER NOT NULL DEFAULT 0,
    lease TEXT,
    expires REAL,
    deadline REAL,
    report_id TEXT REFERENCES resources(id),
    error TEXT,
    PRIMARY KEY(project, request_id)
);
CREATE INDEX agentops_pending ON agentops_queue(status, project, expires);
