-- Zugangsschlüssel optional auf ein Kind beschränken (Eltern erzeugen Schlüssel für ein Kind ohne eigenes Konto)
ALTER TABLE api_token ADD COLUMN student_id INTEGER REFERENCES student(id) ON DELETE CASCADE;
