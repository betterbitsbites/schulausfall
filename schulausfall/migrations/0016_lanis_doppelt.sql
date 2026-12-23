-- Abgleich mit dem Tracker (#10): Lanis-Zugang des Kindes wird auch in einer anderen Instanz genutzt.
-- Datum der letzten Feststellung; NULL = nicht doppelt bzw. noch nicht abgeglichen.
ALTER TABLE student ADD COLUMN lanis_doppelt TEXT;
