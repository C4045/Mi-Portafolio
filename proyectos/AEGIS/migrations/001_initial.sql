CREATE TABLE IF NOT EXISTS principals(token TEXT PRIMARY KEY,id TEXT,workspace TEXT,role TEXT);
              CREATE TABLE IF NOT EXISTS policies(workspace TEXT,version INTEGER,body TEXT,PRIMARY KEY(workspace,version));
              CREATE TABLE IF NOT EXISTS calls(id TEXT PRIMARY KEY,workspace TEXT,agent TEXT,key TEXT,fingerprint TEXT,
                tool TEXT,resource TEXT,args TEXT,version INTEGER,decision TEXT,rule TEXT,state TEXT,created REAL,
                expires REAL,result TEXT,UNIQUE(workspace,agent,key));
              CREATE TABLE IF NOT EXISTS artifacts(id TEXT PRIMARY KEY,workspace TEXT,kind TEXT,body TEXT);
              CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT,workspace TEXT,payload TEXT,
                previous TEXT,mac TEXT);
              CREATE INDEX IF NOT EXISTS call_rate ON calls(workspace,agent,created);
