CREATE TABLE IF NOT EXISTS accounts (
  id TEXT PRIMARY KEY,
  write_hash TEXT NOT NULL UNIQUE,
  read_hash TEXT NOT NULL UNIQUE,
  created_at INTEGER NOT NULL,
  updated_at INTEGER NOT NULL DEFAULT 0,
  revision INTEGER NOT NULL DEFAULT 0,
  digest TEXT,
  payload TEXT
);
CREATE TABLE IF NOT EXISTS enroll_limits (
  bucket TEXT PRIMARY KEY,
  count INTEGER NOT NULL
);
