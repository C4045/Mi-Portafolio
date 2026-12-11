CREATE TABLE lab_runs(id TEXT PRIMARY KEY,workspace TEXT NOT NULL,created REAL NOT NULL,report TEXT,digest TEXT);
CREATE INDEX workspace_lab_runs ON lab_runs(workspace,created,id);
