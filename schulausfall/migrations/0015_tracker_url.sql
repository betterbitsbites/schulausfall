-- Adresse, bei der das Tracker-Token ausgestellt wurde. Ändert sich die Tracker-Adresse, wird nicht gesendet
-- (sonst ginge das Token an einen fremden Server); dann neu anmelden.
ALTER TABLE school ADD COLUMN tracker_url TEXT;
UPDATE school SET tracker_url = rtrim((SELECT value FROM setting WHERE key = 'tracker_url'), '/')
  WHERE tracker_token_enc IS NOT NULL AND (SELECT value FROM setting WHERE key = 'tracker_url') <> '';
