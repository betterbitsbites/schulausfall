# Wünsche und offene Punkte

Liste für die Weiterentwicklung. Erledigtes wird hier gestrichen, nicht als Verlauf geführt.
Gegenstück im Tracker: [schulausfall-tracker/docs/wuensche.md](https://github.com/betterbitsbites/schulausfall-tracker/blob/main/docs/wuensche.md).

## Wünsche

### Umschalter „Vertretung zählt als Ausfall“ in der Statistik

Über der Statistik (und im Kalender) prominent umschaltbar, nicht nur in den Einstellungen:
Vertretung zählt als **Ausfall** oder als **stattgefunden**.

Hintergrund: Vertretungsunterricht halten meist fachfremde oder schulfremde Kräfte (externes
Personal, Ruheständler), oft ohne Unterricht (Gesellschafts- oder Handyspiele). Für die Schüler ist
das faktisch Ausfall.

Umsetzung:
- Die Einstellung unter **Vertretungsarten** bleibt die Zuordnung der Arten; der Umschalter wirkt
  nur auf Zählung und Quote (z. B. Query-Parameter, Standard in den Einstellungen).
- Die Meldung an den Tracker darf davon nie abhängen: gemeldet wird immer `ausfall_vertretung`
  (`meldung_plan.status_v2` leitet die Kategorie aus der Art ab).

## Offene Punkte

- Tracker: Antwort 403 wird immer als „gesperrt“ angezeigt, auch wenn Schule oder Instanz nicht passen.
- Tracker: Token ist nicht an die Tracker-Adresse gebunden (Adresse ändern schickt das Token an den neuen Server).
- Tracker: Einrichtungsseite zeigt eine dort gespeicherte Schulform nicht vorausgewählt.
- Tracker: Taucht eine Klasse erst später im DSB-Plan auf, als Lanis sie schon gemeldet hat, kann der
  Tracker sie unter zwei Schreibweisen zählen (`9a` und `09a`).
- Tracker: Scheitert beim Senden die zweite Meldung, fehlt im Protokoll die Zahl der angenommenen Tage der ersten.
- Manuelle Klassen: bewegliche Ferientage kennt die Instanz nur, wenn sie unter **Ferien** eingetragen sind.
