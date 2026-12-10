-- Kurse, die den Eltern bei der Belegung schon angeboten wurden (neue Kurse erkennen)
CREATE TABLE enrollment_seen (
  student_id INTEGER NOT NULL REFERENCES student(id) ON DELETE CASCADE,
  plan_version_id INTEGER NOT NULL REFERENCES plan_version(id) ON DELETE CASCADE,
  kurs TEXT NOT NULL,
  PRIMARY KEY (student_id, plan_version_id, kurs)
);
