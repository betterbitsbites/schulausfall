ALTER TABLE klasse ADD COLUMN schuljahr TEXT NOT NULL DEFAULT '2026/27';
ALTER TABLE klasse ADD COLUMN tracking_start TEXT;
ALTER TABLE school ADD COLUMN schulform TEXT;

CREATE TABLE period_time (
  school_id INTEGER NOT NULL REFERENCES school(id) ON DELETE CASCADE,
  stunde INTEGER NOT NULL,
  von TEXT NOT NULL,
  bis TEXT NOT NULL,
  PRIMARY KEY (school_id, stunde)
);
CREATE TABLE plan_version (
  id INTEGER PRIMARY KEY,
  klasse_id INTEGER NOT NULL REFERENCES klasse(id) ON DELETE CASCADE,
  gueltig_ab TEXT NOT NULL,
  created_at TEXT,
  quelle TEXT NOT NULL DEFAULT 'manuell' CHECK (quelle IN ('lanis', 'manuell')),
  UNIQUE (klasse_id, gueltig_ab)
);
CREATE TABLE plan_entry (
  id INTEGER PRIMARY KEY,
  plan_version_id INTEGER NOT NULL REFERENCES plan_version(id) ON DELETE CASCADE,
  wochentag INTEGER NOT NULL CHECK (wochentag BETWEEN 0 AND 4),
  stunde INTEGER NOT NULL,
  kurs TEXT NOT NULL,
  raum TEXT, lehrkraft TEXT, lerngruppe TEXT
);
CREATE INDEX idx_plan_entry_version ON plan_entry(plan_version_id, wochentag, stunde);
CREATE TABLE course_alias (
  school_id INTEGER NOT NULL REFERENCES school(id) ON DELETE CASCADE,
  kurs_norm TEXT NOT NULL,
  fach_key TEXT NOT NULL,
  bilingual INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (school_id, kurs_norm)
);
CREATE TABLE enrollment (
  student_id INTEGER NOT NULL REFERENCES student(id) ON DELETE CASCADE,
  plan_version_id INTEGER NOT NULL REFERENCES plan_version(id) ON DELETE CASCADE,
  kurs TEXT NOT NULL,
  PRIMARY KEY (student_id, plan_version_id, kurs)
);
CREATE TABLE manual_entry (
  id INTEGER PRIMARY KEY,
  scope TEXT NOT NULL CHECK (scope IN ('schule', 'klasse', 'schueler')),
  school_id INTEGER REFERENCES school(id) ON DELETE CASCADE,
  klasse_id INTEGER REFERENCES klasse(id) ON DELETE CASCADE,
  student_id INTEGER REFERENCES student(id) ON DELETE CASCADE,
  datum_von TEXT NOT NULL,
  datum_bis TEXT NOT NULL,
  stunde_von INTEGER,
  stunde_bis INTEGER,
  art TEXT NOT NULL CHECK (art IN ('ausfall', 'fehlt')),
  grund TEXT NOT NULL,
  notiz TEXT,
  created_at TEXT,
  CHECK ((scope = 'schule' AND school_id IS NOT NULL AND klasse_id IS NULL AND student_id IS NULL)
      OR (scope = 'klasse' AND klasse_id IS NOT NULL AND school_id IS NULL AND student_id IS NULL)
      OR (scope = 'schueler' AND student_id IS NOT NULL AND school_id IS NULL AND klasse_id IS NULL)),
  CHECK (art = 'ausfall' OR scope = 'schueler'),
  CHECK (datum_bis >= datum_von)
);
CREATE INDEX idx_manual_entry_dates ON manual_entry(datum_von, datum_bis);
CREATE TABLE art_mapping (
  art TEXT PRIMARY KEY,
  kategorie TEXT NOT NULL CHECK (kategorie IN ('ausfall', 'findet_statt')),
  geprueft INTEGER NOT NULL DEFAULT 1
);
INSERT INTO art_mapping(art, kategorie) VALUES
  ('Eigenverantwortliches Arbeiten', 'ausfall'), ('Entfall', 'ausfall'), ('Ausfall', 'ausfall'),
  ('Vertretung', 'findet_statt'), ('Raumänderung', 'findet_statt'), ('Verlegung', 'findet_statt'),
  ('Betreuung', 'ausfall');
CREATE TABLE setting (
  key TEXT PRIMARY KEY,
  value TEXT
);
