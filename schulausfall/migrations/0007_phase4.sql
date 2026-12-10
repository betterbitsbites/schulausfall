-- Phase 4: API-Tokens, Benachrichtigungsstand, Lanis-Schulkalender
CREATE TABLE api_token (
  id INTEGER PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES app_user(id) ON DELETE CASCADE,
  name TEXT NOT NULL,
  token_hash TEXT NOT NULL UNIQUE,
  created_at TEXT,
  last_used TEXT
);
CREATE TABLE notify_state (
  student_id INTEGER NOT NULL REFERENCES student(id) ON DELETE CASCADE,
  datum TEXT NOT NULL,
  payload TEXT NOT NULL,
  PRIMARY KEY (student_id, datum)
);
CREATE TABLE holiday_neu (
  id INTEGER PRIMARY KEY,
  bundesland TEXT NOT NULL,
  school_id INTEGER REFERENCES school(id) ON DELETE CASCADE,
  datum_von TEXT NOT NULL,
  datum_bis TEXT NOT NULL CHECK (datum_bis >= datum_von),
  name TEXT NOT NULL,
  quelle TEXT NOT NULL CHECK (quelle IN ('api', 'manuell', 'lanis'))
);
INSERT INTO holiday_neu(id, bundesland, datum_von, datum_bis, name, quelle)
  SELECT id, bundesland, datum_von, datum_bis, name, quelle FROM holiday;
DROP TABLE holiday;
ALTER TABLE holiday_neu RENAME TO holiday;
CREATE INDEX holiday_bl ON holiday(bundesland, datum_von);
ALTER TABLE manual_entry ADD COLUMN quelle TEXT NOT NULL DEFAULT 'manuell';
