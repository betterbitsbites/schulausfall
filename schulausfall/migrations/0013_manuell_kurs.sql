-- Ausfall eines einzelnen Kurses (Tipp auf das Fach); NULL = alle Kurse der Stunde(n)
ALTER TABLE manual_entry ADD COLUMN kurs TEXT;
