-- Zustimmung für Lanis-Klassen (Meldung plan) getrennt von der für den Vertretungsplan (vp)
ALTER TABLE school ADD COLUMN tracker_zustimmung_plan TEXT;
