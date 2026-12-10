# Klassen-Links von außen erreichbar machen (Cloudflare Tunnel)

Die App läuft im LAN über HTTP. Damit andere Eltern einen Klassen-Link (`/k/<token>`) öffnen können,
braucht es einen Zugang von außen. Empfohlen: **Cloudflare Tunnel** (`cloudflared`) – kein offener Port
im Router, TLS macht Cloudflare.

**Wichtig: nur die öffentlichen Pfade freigeben.** Anmeldung, Einstellungen, Lanis-Zugänge und die
Home-Assistant-Ansicht bleiben im LAN. Dafür im Tunnel eine Pfad-Regel setzen:

| Pfad (Regex) | Ziel |
|---|---|
| `^/(k/|static/)` | `http://<IP-der-App>:8080` |
| alles andere | `http_status:404` |

## Variante A: Tunnel im Cloudflare-Dashboard (Zero Trust → Networks → Tunnels)

1. Tunnel anlegen, `cloudflared` nach Anleitung installieren (eigener Container oder im App-Container:
   `apt install cloudflared` aus dem Cloudflare-Repository, dann `cloudflared service install <TOKEN>`).
2. *Public Hostname* hinzufügen: Subdomain z. B. `schulausfall`, Domain wählen,
   **Path** `^/(k/|static/)`, Service `HTTP` → `<IP-der-App>:8080`.
3. Keinen zweiten Hostname ohne Pfad anlegen (sonst wäre die Anmeldeseite öffentlich).

## Variante B: Konfigurationsdatei (`/etc/cloudflared/config.yml`)

```yaml
tunnel: <TUNNEL-ID>
credentials-file: /etc/cloudflared/<TUNNEL-ID>.json
ingress:
  - hostname: schulausfall.example.de
    path: ^/(k/|static/)
    service: http://<ip>:8080
  - service: http_status:404
```

## Danach in der App

Einstellungen → **Klassen-Links**: als *Öffentliche Adresse* `https://schulausfall.example.de` eintragen,
Link für die Klasse erzeugen und weitergeben. „Neu erzeugen“ macht den alten Link sofort ungültig,
„entfernen“ schaltet ihn ab.

## Was der Link zeigt – und was nicht

- Zeigt: Ausfälle und Vertretungen der Klasse heute und am nächsten Schultag (mit der Art aus dem
  Vertretungsplan, z. B. „Entfall“), Quote je Fach im laufenden Halbjahr, `…/k/<token>.json` als Export.
- Zeigt nie: Namen, Fehlzeiten/Krankheit, Einträge für ein einzelnes Kind, Lehrkräfte/Vertreter, Räume,
  eure freien Texte zu Klassen-Einträgen (nur „fällt aus“).
- Schutz: Link nicht erratbar (zufälliger Schlüssel), max. 60 Aufrufe pro Minute je Besucher,
  Suchmaschinen ausgeschlossen, der Schlüssel landet nicht im Log der App.
  Cloudflare selbst sieht die aufgerufenen Adressen (wie jeder Proxy). Das Zugriffslog von gunicorn ist
  im mitgelieferten Dienst aus – bitte nicht mit `--access-logfile` einschalten, sonst stehen die Links im Log.
- Die Kurskürzel aus dem Stundenplan (z. B. `071E04`) sind sichtbar.
