# Schulausfall

Erfasst automatisch, welcher Unterricht ausfällt, und wertet das über Halbjahre aus – je Kind, Klasse und Fach.
Quellen: Schulportal Hessen (Lanis: Stundenplan, Vertretungsplan, Schulkalender, „Mein Unterricht“) und
optional DSBmobile (Vertretungspläne der ganzen Schule). Lanis und DSBmobile zeigen nur heute und morgen –
die App sichert jeden Tag.

## Installation / Update (Proxmox)

Auf dem Proxmox-Host als root:

```bash
bash -c "$(curl -fsSL https://raw.githubusercontent.com/betterbitsbites/schulausfall/main/ct/schulausfall.sh)"
```

- Erster Lauf: legt einen Debian-LXC an (Tag `schulausfall`), installiert die App und gibt die URL aus.
- Jeder weitere Lauf: erkennt den Container, sichert die Datenbank
  (`/var/lib/schulausfall/backups/`, die letzten 10) und aktualisiert auf den neuesten Stand.
  Im Container geht auch einfach `update`.

## Erster Start

`http://<ip>:8080` im Browser öffnen (aus dem Heimnetz):

1. E-Mail und Passwort festlegen – das ist das Elternkonto. Die Seite gibt es nur, solange noch kein Konto
   existiert, und nur direkt aus dem Heimnetz (nicht über einen Tunnel).
2. Sofort danach der leere Stundenplan: Stunde antippen, Fach wählen. Wer Lanis hat oder den
   Vertretungsplan über DSBmobile bekommt, tippt oben auf den passenden Hinweis.
3. **Fertig** → Name des Kindes, Klasse, Schule (überspringbar, die Startseite erinnert daran).

## Bedienung

Das Menü richtet sich nach den eingerichteten Zugängen: je Schule ein Eintrag für **Lanis**
(Heute/Morgen, Stundenplan, Fächer, Statistik), **DSBmobile** (Auswertung der ganzen Schule) und
**Von Hand** (Heute/Morgen zum Antippen, Stundenplan, Statistik). Auf dem Handy klappt es über
**☰ Menü** auf. Mit mehreren Schulen zeigt die Startseite je Eintrag eine Kachel mit den Ausfällen heute
und am nächsten Schultag.

**Heute/Morgen** zeigt je Kind den Tag und den nächsten Schultag; mit ← und → blättert man tageweise
zurück und vor. Ein Fach antippen meldet es als ausgefallen (erneut tippen nimmt es zurück) – auch bei
Lanis, wenn etwas ausfällt, das nicht im Vertretungsplan steht. Hinter jedem Status steht klein, woher die Angabe stammt (Lanis, Lanis-Kalender,
Lanis-Anwesenheit, Eintrag, Vorabstand). Auf dem Handy zeigt der Stundenplan einen Tag je Reiter
(Mo–Fr, heute vorgewählt), breite Tabellen lassen sich seitlich wischen.

**Einrichten**:
- **Zugänge** mit Status des letzten Abrufs (ein rotes „!“ am Menü zeigt einen Fehler). Je Zugang:
  Zugangsdaten, Stundenplan, Belegung, Fächerzuordnung, Halbjahre, Protokoll, **Jetzt abrufen** und
  eigene **Abrufzeiten** (leer = Standard).
- **Zugang hinzufügen**: Von Hand, Lanis (Lanis-Schulnummer steht in der Login-Adresse nach `?i=`;
  beim Anlegen ruft die App sofort alles einmal ab), DSBmobile.
- **Schulen, Klassen, Kinder**, **Ferien**, **Einstellungen** (Standard-Abrufzeiten, Vertretungsarten,
  Konten, Tracker, Home Assistant, Benachrichtigung, Klassen-Links).

## Abrufzeiten

Standard (so wenige Abrufe wie möglich), änderbar unter **Einrichten → Einstellungen → Abrufzeiten**,
wirkt ohne Neustart; je Zugang auch eigene Zeiten:

| Was | Wann |
|---|---|
| Vertretungsplan (Lanis) | Mo–Fr 6:30, 7:00, 7:30, 10:00, 13:30; So–Do 19:00 |
| Stundenplan (Lanis) | Mo–Fr 6, 7, 8 und 13 Uhr |
| Mein Unterricht (Lanis) | Mo–Fr 17 Uhr |
| Ferien/Feiertage (openholidaysapi.org) | montags 5:00 |
| Schulkalender (Lanis) | montags 5:10 |
| DSBmobile (ganze Schule) | Mo–Fr 7:30 und 15:30; So–Do 20:00 |
| Senden an den Tracker | Mo–Fr 16:00; So–Do 20:30 |

Unveränderte Pläne werden nur protokolliert, nicht erneut gespeichert.

## Stundenplan, Kalender, Status

- **Stundenplan:** wird aus Lanis übernommen (Gesamtplan der Klasse, mit „gültig ab“); von Hand bearbeitete
  Versionen bleiben unangetastet. Ändern: Stunde antippen, Fach wählen (oder weiteren Kurs, „Kein Unterricht“) –
  gilt für die ganze Version; für einen Wechsel ab einem Datum eine neue Version anlegen. Alte Tage werden mit dem damals gültigen Plan ausgewertet.
- **Belegung:** je Schüler in Zeitfenstern mit mehreren Kursen (WU, WPU, BILI, Religion/Ethik) den Kurs wählen.
- **Status je Stunde:** stattgefunden · mit Vertretung · ausgefallen · gefehlt · unbekannt.
  Quote = ausgefallen ÷ (geplant − unbekannt). Über der Statistik umschaltbar, ob Vertretung als
  stattgefunden (Standard) oder als Ausfall zählt; die Meldung an den Tracker hängt davon nicht ab.
- **Eigene Einträge** im Kalender: ganzer Tag ausgefallen (Klasse oder Schule), krank/gefehlt, einzelne Stunden,
  auch im Voraus. Eigene Einträge haben Vorrang.
- **Ferien und Feiertage** automatisch; bewegliche Ferientage und pädagogische Tage (zählen als Ausfall) aus
  dem Lanis-Schulkalender; weitere Schließtage unter **Ferien**.
- **Einstellungen → Vertretungsarten:** welche Vertretungs-„Art“ als Ausfall zählt (neue Arten werden markiert).
- **Konten:** Schüler sehen nur den eigenen Plan und Kalender.

## Statistik und Fächer

- **Statistik** je Kind oder Klasse; Zeitraum: Halbjahr, Schuljahr, diese Woche, letzte 2 Wochen, letzter Monat,
  letzte 2 oder 3 Monate oder eigener Zeitraum (von/bis); Filter nach Grund, CSV-Export. Die festen Zeiträume
  zählen Schultage: Ferien und schulfreie Tage verlängern das Fenster nach hinten („letzte 2 Wochen“ = die
  letzten zwei Wochen mit Unterricht). Gezählt wird bis heute; angekündigte Ausfälle von morgen kommen erst
  am Tag selbst dazu.
  Halbjahre werden automatisch angelegt (Grenzen unter Einrichtung änderbar).
- **Fächer:** letzte Stunden und Themen aus „Mein Unterricht“ mit Link ins Schulportal; Fehlzeiten aus der
  Lanis-Anwesenheit zählen als „gefehlt“. Zuordnung Lanis-Kurs ↔ Stundenplan prüfbar und von Hand änderbar.
- Vertretungsplan-Zeilen ohne passenden Kurs: **Einrichten → Zugang → Nicht zugeordnete Zeilen**.

## DSBmobile: ganze Schule

Bietet die Schule DSBmobile an, unter **Einrichten → Zugang hinzufügen → DSBmobile** den Zugang der Schule hinterlegen.
Dann werden die Untis-Vertretungspläne der **ganzen Schule** abgerufen – ohne Stundenpläne, nur die Abweichungen.

- Gespeichert wird je Zeile nur Klasse, Stunde, Art und das geplante Fach – nie Lehrkräfte, Räume oder Texte.
- Kategorien: *Ausfall* (ohne Ersatz, z. B. EVA), *Ausfall + Vertretung*, *Ausfall + Betreuung*;
  Raumvertretung und Klausur zählen nicht. Unbekannte Arten werden „unklar“, Fachkürzel bekommen einen
  Vorschlag (`E`, `Q1E_LK02` → englisch) – beides unter **DSBmobile → Arten und Fächer** prüfen.
  Fächer, die kein Unterricht sind (z. B. `GTAB` = Ganztagsangebot), auf **ignorieren** stellen.
- Gezählt werden Klassenstunden: Mehrere Kurse einer Klasse in derselben Stunde (Religion/Ethik, WPU-Band)
  zählen einmal, mit der schwersten Kategorie. Untis führt einen klassenübergreifenden Kurs bei jeder Klasse,
  aus der jemand teilnimmt; er zählt bei jeder dieser Klassen, weil deren Schüler betroffen sind.
- Ein Tag zählt nur, wenn am Tag selbst abgerufen wurde; verpasste Tage bleiben unbekannt.
- Das Klassenverzeichnis wächst automatisch aus dem Plan; Lücken werden ergänzt (08e → 08a–08d).
- Seite **Schule:** Ausfall je Klasse und Stufe.

Die DSBmobile-Schnittstelle ist nicht offiziell dokumentiert; vor dem Einsatz die Nutzungsbedingungen prüfen.

## Schulausfall-Tracker

Der [schulausfall-tracker](https://github.com/betterbitsbites/schulausfall-tracker) wertet Ausfall
schulübergreifend aus. Unter **Einstellungen → Tracker**:

1. Tracker-Adresse (z. B. `http://<ip>:8090`) und optional einen Kontakt für den Betreiber eintragen.
2. Je Schule Kreisschlüssel und Schulform prüfen, dann **Beim Tracker anmelden**. Jede Schule bekommt
   eine eigene Anmeldung; das Token wird verschlüsselt gespeichert.
3. **Vorschau** ansehen (genau die Daten der nächsten Meldung) und **Zustimmen und Senden einschalten**.
   Ohne Zustimmung wird nichts gesendet; ausschalten geht jederzeit.

Gesendet werden die letzten 14 Tage (spätere Korrekturen kommen so mit): die Schule (Name, Schulnummer,
Kreis, Schulform) und je Klasse nur Klasse, Stufe, Tag, Stunde, Fach und Kategorie, nie Personen, Räume
oder Texte. Öffentlich gezählt wird erst, wenn der Betreiber die Anmeldung freigibt. Lehnt der
Tracker das Token ab oder sperrt die Anmeldung, hört das Senden auf und die Seite zeigt den Grund.
Gemeldet werden drei Arten: der Vertretungsplan aus DSBmobile für die ganze Schule (`vp`, nur
Abweichungen), Lanis-Klassen mit Stundenplan (`plan`, jede Stunde mit Status) und Klassen ohne Lanis
mit Stundenplan von Hand (`manuell`, siehe unten). Ein Tag einer
Lanis-Klasse geht nur ein, wenn für ihn der Vertretungsplan abgerufen wurde. Hat eine Schule beides,
zählt für eine Lanis-Klasse an diesem Tag nur die genauere `plan`-Meldung.

## Ohne Lanis: Ausfälle von Hand melden

Für eine Klasse ohne Lanis-Zugang: **Einrichten → Zugang hinzufügen → Von Hand** (beim ersten Start
automatisch) und den Stundenplan antippen; alternativ auf der Stundenplan-Seite einer Klasse
**Stundenplan von Hand anlegen**. Danach in der Tagesansicht auf ein Fach tippen, wenn es ausgefallen
ist (nochmal tippen nimmt es zurück). Es fällt nur dieser Kurs aus, parallele Kurse derselben Stunde
nicht. Was nicht angetippt wird, gilt als stattgefunden („nicht gemeldet“), denn niemand meldet
jeden Tag ohne Ausfall. Erfasst wird ab „Tracking ab“ der Klasse, sonst ab Anlage des Plans, nur bis heute und nur im
Schuljahr der Klasse; eine Klasse ohne Kind meldet nichts. Bewegliche Ferientage und andere
schulfreie Tage unter **Ferien** von Hand eintragen, sonst zählen sie als Schultage ohne Ausfall.

**Wechsel zu Lanis:** Auf der Zugangsseite der Klasse (**Einrichten → Von Hand · Klasse …**) unter
**Zu Lanis wechseln** Schulnummer, Klassenname wie in Lanis, Lanis-Benutzer und Passwort des Kindes
und den Wechseltag eintragen. Tage davor bleiben von Hand erfasst (auch in Statistik und Tracker),
ab dem Wechseltag gilt der Lanis-Vertretungsplan. Der Lanis-Stundenplan gilt frühestens ab dem
Wechseltag, der eigene Plan bleibt als ältere Version. Gibt es die Schule mit dieser Schulnummer schon,
wandert die Klasse dorthin. Werden Lanis-Daten direkt beim Kind eingetragen, gilt der Wechsel ab heute.
Fällt der Zugang weg: auf der Lanis-Zugangsseite **Lanis-Zugang fällt weg** – die Zugangsdaten der
Klasse werden gelöscht, ab dem gewählten Tag wird wieder von Hand erfasst. DSBmobile lässt sich für
dieselbe Schule zusätzlich einrichten; die Klasse bleibt dabei „Von Hand“.

## Weiterentwicklung

Wünsche und offene Punkte stehen als [Issues](../../issues) auf GitHub.

## Home Assistant

Ansicht im Dashboard, Sensor „Ausfälle morgen“ und Push-Nachricht bei Änderungen:
[docs/home-assistant.md](docs/home-assistant.md). Zugangsschlüssel und Webhook unter **Einstellungen**.

## Klassen-Link (öffentlich, ohne Anmeldung)

Unter **Einstellungen → Klassen-Links** pro Klasse einen geheimen Link erzeugen (`/k/…`), z. B. für andere
Eltern der Klasse: Ausfälle heute/nächster Schultag und Quote je Fach im Halbjahr – ohne Namen, Fehlzeiten
oder Einträge für einzelne Kinder. Neu erzeugen macht den alten Link ungültig.
Von außen erreichbar über Cloudflare Tunnel, nur für `/k/` und `/static/`: [docs/cloudflared.md](docs/cloudflared.md).
Klassen-Export (JSON, versioniert): `GET /api/v1/export?klasse=<id>` mit Eltern-Zugangsschlüssel.

## Daten und Sicherheit

- Lanis- und DSB-Passwörter verschlüsselt in der Datenbank, Schlüssel in `/etc/schulausfall/secret.key`.
- Keine Zugangsdaten, Schülernamen oder Schuldaten im Repository; Testdaten sind anonymisiert.

## Entwicklung

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest -q
# Login-Test / Rohseiten speichern (landen in capture/, nicht im Repository):
.venv/bin/python -m schulausfall.capture --school-id <ID> --user <lanis-user> --klasse 09a
```
