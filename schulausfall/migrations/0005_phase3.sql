-- Phase 3: Kategorie Vertretung, Ferien, Zeitabschnitte, Lanis "mein Unterricht"
CREATE TABLE art_mapping_neu (
  art TEXT PRIMARY KEY,
  kategorie TEXT NOT NULL CHECK (kategorie IN ('ausfall', 'vertretung', 'findet_statt')),
  geprueft INTEGER NOT NULL DEFAULT 1
);
INSERT INTO art_mapping_neu SELECT art, kategorie, geprueft FROM art_mapping;
DROP TABLE art_mapping;
ALTER TABLE art_mapping_neu RENAME TO art_mapping;
UPDATE art_mapping SET kategorie='vertretung' WHERE art IN ('Vertretung', 'Raumänderung', 'Verlegung') AND kategorie='findet_statt';
UPDATE course_alias SET fach_key='erdkunde' WHERE fach_key='sonstiges' AND (kurs_norm LIKE 'geo%' OR kurs_norm GLOB '[0-9][0-9][0-9]geo*');

CREATE TABLE holiday (
  id INTEGER PRIMARY KEY,
  bundesland TEXT NOT NULL,
  datum_von TEXT NOT NULL,
  datum_bis TEXT NOT NULL CHECK (datum_bis >= datum_von),
  name TEXT NOT NULL,
  quelle TEXT NOT NULL CHECK (quelle IN ('api', 'manuell'))
);
CREATE INDEX holiday_bl ON holiday(bundesland, datum_von);

CREATE TABLE term (
  id INTEGER PRIMARY KEY,
  school_id INTEGER NOT NULL REFERENCES school(id) ON DELETE CASCADE,
  schuljahr TEXT NOT NULL,
  name TEXT NOT NULL,
  datum_von TEXT NOT NULL,
  datum_bis TEXT NOT NULL CHECK (datum_bis >= datum_von),
  UNIQUE (school_id, name)
);

CREATE TABLE lanis_kurs (
  id INTEGER PRIMARY KEY,
  student_id INTEGER NOT NULL REFERENCES student(id) ON DELETE CASCADE,
  lanis_id INTEGER NOT NULL,
  name TEXT NOT NULL,
  lehrkraft TEXT NOT NULL DEFAULT '',
  kurs TEXT,
  kurs_manuell INTEGER NOT NULL DEFAULT 0,
  aktiv INTEGER NOT NULL DEFAULT 1,
  UNIQUE (student_id, lanis_id)
);

CREATE TABLE lanis_eintrag (
  id INTEGER PRIMARY KEY,
  lanis_kurs_id INTEGER NOT NULL REFERENCES lanis_kurs(id) ON DELETE CASCADE,
  datum TEXT NOT NULL,
  stunde_von INTEGER,
  stunde_bis INTEGER,
  thema TEXT NOT NULL DEFAULT '',
  anker TEXT NOT NULL DEFAULT '',
  anwesenheit TEXT,
  UNIQUE (lanis_kurs_id, datum, stunde_von)
);
