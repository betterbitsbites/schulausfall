-- DSBmobile: schulweite Erfassung ohne Stundenplan (Meldeformat v2, Erfassungsart "vp").
-- Gespeichert werden nie Vertreter, Räume oder Texte.
ALTER TABLE school ADD COLUMN dsb_user TEXT;
ALTER TABLE school ADD COLUMN dsb_password_enc TEXT;
ALTER TABLE school ADD COLUMN kreis TEXT;  -- Kreisschlüssel (AGS, 5 Ziffern)

CREATE TABLE dsb_tag (
  school_id INTEGER NOT NULL REFERENCES school(id) ON DELETE CASCADE,
  datum TEXT NOT NULL,
  stand TEXT,
  abgerufen_am TEXT NOT NULL,
  am_tag INTEGER NOT NULL DEFAULT 0,  -- 1 = am Tag selbst abgerufen (nur dann zählt der Tag)
  PRIMARY KEY (school_id, datum)
);

CREATE TABLE dsb_eintrag (
  school_id INTEGER NOT NULL REFERENCES school(id) ON DELETE CASCADE,
  datum TEXT NOT NULL,
  klasse TEXT NOT NULL,
  stunde INTEGER NOT NULL,
  art TEXT NOT NULL,
  fach TEXT NOT NULL
);
CREATE INDEX dsb_eintrag_tag ON dsb_eintrag(school_id, datum);

CREATE TABLE dsb_art (
  art TEXT PRIMARY KEY,
  kategorie TEXT NOT NULL CHECK (kategorie IN
    ('ausfall', 'ausfall_vertretung', 'ausfall_betreuung', 'nicht_melden', 'unklar')),
  geprueft INTEGER NOT NULL DEFAULT 1
);
INSERT INTO dsb_art(art, kategorie) VALUES
  ('Entfall', 'ausfall'), ('Eigenverantwortliches Arbeiten', 'ausfall'), ('EVA', 'ausfall'),
  ('Freisetzung', 'ausfall'), ('Vertretung', 'ausfall_vertretung'), ('Statt-Vertretung', 'ausfall_vertretung'),
  ('Sondereinsatz', 'ausfall_vertretung'), ('Betreuung', 'ausfall_betreuung'), ('Aufsicht', 'ausfall_betreuung'),
  ('Mitbetreuung', 'ausfall_betreuung'), ('Raum-Vtr.', 'nicht_melden'), ('Raumänderung', 'nicht_melden'),
  ('Verlegung', 'nicht_melden'), ('Tausch', 'nicht_melden'), ('Klausur', 'nicht_melden'),
  ('Fällt aus', 'ausfall'), ('Aufgaben', 'ausfall'), ('Vorziehung', 'nicht_melden');

CREATE TABLE dsb_fach (
  school_id INTEGER NOT NULL REFERENCES school(id) ON DELETE CASCADE,
  code TEXT NOT NULL,
  fach TEXT NOT NULL,
  geprueft INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (school_id, code)
);

CREATE TABLE dsb_klasse (
  school_id INTEGER NOT NULL REFERENCES school(id) ON DELETE CASCADE,
  schuljahr TEXT NOT NULL,
  name TEXT NOT NULL,
  stufe INTEGER,  -- NULL, wenn aus dem Namen nicht ableitbar
  ergaenzt INTEGER NOT NULL DEFAULT 0,  -- 1 = per Lückenschluss angelegt, noch nicht im Plan gesehen
  PRIMARY KEY (school_id, schuljahr, name)
);

CREATE TABLE dsb_abruf (
  id INTEGER PRIMARY KEY,
  school_id INTEGER NOT NULL REFERENCES school(id) ON DELETE CASCADE,
  zeit TEXT NOT NULL,
  ok INTEGER NOT NULL,
  seiten INTEGER NOT NULL DEFAULT 0,
  fehler TEXT
);
