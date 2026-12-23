-- E-Mail-Bestätigung beim Tracker (#9): NULL = beim Tracker nicht möglich/unbekannt, 0 = offen, 1 = bestätigt
ALTER TABLE school ADD COLUMN tracker_bestaetigt INTEGER;
ALTER TABLE school ADD COLUMN tracker_bestaetigung_noetig INTEGER NOT NULL DEFAULT 0;
