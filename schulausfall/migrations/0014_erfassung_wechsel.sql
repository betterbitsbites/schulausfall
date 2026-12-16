-- Wechsel der Erfassungsart einer Klasse: ab Datum `ab` von Hand ('manuell') oder per Lanis ('lanis').
-- Tage vor dem ersten Wechsel gelten als das Gegenteil des ersten Wechsels.
CREATE TABLE erfassung_wechsel (
  klasse_id INTEGER NOT NULL REFERENCES klasse(id) ON DELETE CASCADE,
  ab TEXT NOT NULL,
  art TEXT NOT NULL CHECK (art IN ('manuell', 'lanis')),
  PRIMARY KEY (klasse_id, ab)
);
