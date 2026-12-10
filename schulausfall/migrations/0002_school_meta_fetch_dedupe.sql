ALTER TABLE school ADD COLUMN ort TEXT;
ALTER TABLE school ADD COLUMN bundesland TEXT NOT NULL DEFAULT 'HE';
ALTER TABLE vp_fetch ADD COLUMN content_hash TEXT;
ALTER TABLE vp_fetch ADD COLUMN same_as_fetch_id INTEGER REFERENCES vp_fetch(id);
