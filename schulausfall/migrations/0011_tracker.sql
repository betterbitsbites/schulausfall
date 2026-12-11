ALTER TABLE school ADD COLUMN tracker_instanz TEXT;
ALTER TABLE school ADD COLUMN tracker_token_enc TEXT;
ALTER TABLE school ADD COLUMN tracker_status TEXT;
ALTER TABLE school ADD COLUMN tracker_zustimmung TEXT;
ALTER TABLE school ADD COLUMN tracker_gestoppt TEXT;

CREATE TABLE tracker_sendung (
  id INTEGER PRIMARY KEY,
  school_id INTEGER NOT NULL REFERENCES school(id) ON DELETE CASCADE,
  zeit TEXT NOT NULL,
  ok INTEGER NOT NULL,
  angenommen INTEGER,
  abgelehnt INTEGER,
  fehler TEXT
);
CREATE INDEX tracker_sendung_schule ON tracker_sendung(school_id, id)
