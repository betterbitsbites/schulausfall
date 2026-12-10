# Home Assistant anbinden

Alles läuft lokal über http. In der App unter **Einstellungen → Zugangsschlüssel** einen Schlüssel erzeugen
(Eltern-Konto: alle Kinder; Schüler-Konto: nur das eigene Kind). Der Schlüssel wird nur einmal angezeigt.

Im Folgenden: App unter `http://<ip>:8080`, Schlüssel `sa_…`.

## 1. Ansicht im Dashboard

Karte **Webseite** (iframe) mit der Adresse, die beim Erzeugen des Schlüssels angezeigt wird:

```yaml
type: iframe
url: http://<ip>:8080/panel/sa_…
aspect_ratio: 120%
```

Die Ansicht braucht keine Anmeldung (der Schlüssel steckt in der Adresse) und lädt sich alle 5 Minuten neu.
Läuft Home Assistant über **https**, blockiert der Browser eine http-Seite im iframe – dann die App ebenfalls über
https erreichbar machen oder den Link „In der App öffnen“ nutzen.
Schlüssel widerrufen = Ansicht sofort gesperrt.

## 2. Sensor „Ausfälle morgen“

`configuration.yaml` (Schlüssel in `secrets.yaml` als `schulausfall_token: "Bearer sa_…"`):

```yaml
rest:
  - resource: http://<ip>:8080/api/v1/schueler/1
    headers:
      Authorization: !secret schulausfall_token
    scan_interval: 600
    sensor:
      - name: "Schulausfall Anna morgen"
        value_template: "{{ value_json.tage[1].ausfaelle }}"
        unit_of_measurement: "Std."
        json_attributes_path: "$.tage[1]"
        json_attributes: [datum, vorab, stunden]
      - name: "Schulausfall Anna heute"
        value_template: "{{ value_json.tage[0].ausfaelle }}"
        unit_of_measurement: "Std."
```

Die Schüler-ID steht in der App in der Adresse (z. B. `/kalender/s1` → 1). `GET /api/v1/schueler` liefert alle Kinder.

Antwort (gekürzt):

```json
{"schueler": "Anna", "klasse": "2026/27-09a",
 "tage": [{"datum": "2026-12-10", "relativ": "heute", "vorab": false, "ausfaelle": 0, "stunden": [...]},
          {"datum": "2026-12-11", "relativ": "morgen", "vorab": true, "ausfaelle": 1,
           "stunden": [{"stunde": 1, "kurs": "M", "fach": "Mathematik", "status": "ausgefallen", "grund": "Entfall"}]}]}
```

`status`: `stattgefunden`, `vertretung`, `ausgefallen`, `gefehlt`, `unbekannt`.

## 3. Push-Nachricht bei Änderungen

In Home Assistant eine Automation mit Webhook-Auslöser anlegen; die Webhook-ID in der App unter
**Einstellungen → Benachrichtigung** als `http://<HA>:8123/api/webhook/<ID>` eintragen und „Test senden“.

```yaml
alias: Schulausfall melden
trigger:
  - platform: webhook
    webhook_id: schulausfall-geheim-123
    allowed_methods: [POST]
    local_only: true
action:
  - service: notify.mobile_app_handy
    data:
      title: "Schulausfall"
      message: "{{ trigger.json.text }}"
```

Die App sendet nach jedem Abruf des Vertretungsplans nur, wenn sich für heute oder den nächsten Schultag etwas ändert,
z. B. `Anna, morgen (Fr 11.12.): fällt aus 1. Mathematik (Entfall)`. Weitere Felder: `schueler`, `datum`, `relativ`,
`neu`, `geaendert` (anderer Grund), `entfallen`, `ausfaelle`. Ist Home Assistant nicht erreichbar, wird beim nächsten Abruf erneut gesendet.

„Speichern und Test senden“ schickt `Test von schulausfall` – kommt die Nachricht aufs Handy, stimmt alles.

Achtung: Home Assistant bestätigt auch Aufrufe an eine falsch geschriebene Webhook-ID. „Test gesendet“ heißt also nur,
dass HA erreichbar ist. Löst die Automation nicht aus („Zuletzt ausgelöst: Nie“), steht der Grund im HA-Protokoll
(Einstellungen → System → Protokolle, Suche „webhook“):

- „Received message for unregistered webhook …“ → die `webhook_id` der Automation weicht von der ID in der App-Adresse ab
  (die HA-Oberfläche erzeugt beim Anlegen eine eigene zufällige ID).
- „Received remote request for local webhook …“ → HA hält die App nicht für lokal (anderes Netz, NAT/Proxy):
  `local_only: false` setzen; die geheime ID schützt weiterhin.
- Webhook-Adresse ohne `/` am Ende (sonst 404; die App entfernt ihn beim Speichern selbst).

„morgen“ ist immer der nächste Unterrichtstag (Wochenende, Ferien und Feiertage werden übersprungen).
