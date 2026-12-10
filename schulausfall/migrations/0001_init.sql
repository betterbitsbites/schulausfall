CREATE TABLE school (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  lanis_school_id TEXT NOT NULL
);
CREATE TABLE klasse (
  id INTEGER PRIMARY KEY,
  school_id INTEGER NOT NULL REFERENCES school(id),
  name TEXT NOT NULL
);
CREATE TABLE student (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  klasse_id INTEGER NOT NULL REFERENCES klasse(id),
  lanis_user TEXT,
  lanis_password_enc TEXT,
  fetch_enabled INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE app_user (
  id INTEGER PRIMARY KEY,
  username TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK (role IN ('eltern', 'schueler')),
  student_id INTEGER REFERENCES student(id)
);
CREATE TABLE vp_fetch (
  id INTEGER PRIMARY KEY,
  klasse_id INTEGER NOT NULL REFERENCES klasse(id),
  fetched_at TEXT NOT NULL,
  ok INTEGER NOT NULL,
  error TEXT,
  raw_html TEXT
);
CREATE TABLE vp_day (
  id INTEGER PRIMARY KEY,
  fetch_id INTEGER NOT NULL REFERENCES vp_fetch(id) ON DELETE CASCADE,
  day TEXT NOT NULL,
  relative TEXT CHECK (relative IN ('heute', 'morgen')),
  last_updated TEXT
);
CREATE TABLE vp_row (
  id INTEGER PRIMARY KEY,
  vp_day_id INTEGER NOT NULL REFERENCES vp_day(id) ON DELETE CASCADE,
  stunde_von INTEGER NOT NULL,
  stunde_bis INTEGER NOT NULL,
  klassen TEXT NOT NULL,
  vertretung TEXT, lehrkraft TEXT, art TEXT, fach TEXT, fach_alt TEXT, raum TEXT, hinweis TEXT
);
CREATE INDEX idx_vp_fetch_klasse ON vp_fetch(klasse_id, fetched_at);
CREATE INDEX idx_vp_day_day ON vp_day(day);
