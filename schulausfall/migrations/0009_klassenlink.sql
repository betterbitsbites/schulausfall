-- Phase 5: geheimer Klassen-Link (/k/<token>) ohne Login; NULL = aus
ALTER TABLE klasse ADD COLUMN public_token TEXT;
CREATE UNIQUE INDEX klasse_public_token ON klasse(public_token);
