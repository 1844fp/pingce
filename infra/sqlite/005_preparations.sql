CREATE TABLE preparations(id TEXT PRIMARY KEY, project TEXT NOT NULL, suite TEXT NOT NULL, dataset_id TEXT NOT NULL REFERENCES resources(id), baseline_target_id TEXT NOT NULL REFERENCES resources(id), regression_target_id TEXT REFERENCES resources(id), created REAL NOT NULL);
CREATE INDEX preparation_project_suite ON preparations(project,suite,created);
