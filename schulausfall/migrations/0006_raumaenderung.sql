-- Raumänderung/Verlegung sind an sich kein relevanter Vorgang: Voreinstellung „findet statt“.
-- Vertretung ergibt sich aus abweichendem Vertreter (status.py). Von Eltern gesetzte Werte bleiben.
UPDATE art_mapping SET kategorie='findet_statt' WHERE art IN ('Raumänderung', 'Verlegung') AND kategorie='vertretung';
