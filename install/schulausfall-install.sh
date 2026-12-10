#!/usr/bin/env bash
# Läuft im Container. Aufruf: schulausfall-install.sh install|update
set -euo pipefail

APP=/opt/schulausfall
DATA=/var/lib/schulausfall
ETC=/etc/schulausfall
REPO=https://github.com/betterbitsbites/schulausfall.git
BRANCH=main
KEEP_BACKUPS=10

msg() { printf '\e[1;34m»\e[0m %s\n' "$*"; }

flask_cmd() {
  # shellcheck disable=SC2016
  runuser -u schulausfall -- bash -c 'set -a; . "$0"; export TZ=Europe/Berlin; exec "$1/.venv/bin/flask" --app schulausfall "${@:2}"' \
    "$ETC/env" "$APP" "$@"
}

health() {
  for _ in $(seq 1 30); do
    if curl -fs -o /dev/null http://127.0.0.1:8080/login; then return 0; fi
    sleep 1
  done
  echo "Dienst antwortet nicht – siehe: journalctl -u schulausfall -n 50" >&2
  return 1
}

install_app() {
  msg "Pakete installieren"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update -qq
  apt-get install -y -qq python3-venv python3-pip git sqlite3 curl ca-certificates >/dev/null
  ln -sf /usr/share/zoneinfo/Europe/Berlin /etc/localtime
  echo "Europe/Berlin" > /etc/timezone

  id schulausfall >/dev/null 2>&1 || useradd --system --home-dir "$DATA" --shell /usr/sbin/nologin schulausfall
  if [ ! -d "$APP/.git" ]; then
    msg "Code holen"
    git clone -q --branch "$BRANCH" "$REPO" "$APP"
  fi

  msg "Python-Umgebung einrichten"
  python3 -m venv "$APP/.venv"
  "$APP/.venv/bin/pip" install -q --upgrade pip
  rm -rf "$APP/build"
  "$APP/.venv/bin/pip" install -q "$APP"

  install -d -m 0700 -o schulausfall -g schulausfall "$DATA" "$DATA/backups"
  install -d -m 0750 -o root -g schulausfall "$ETC"
  if [ ! -f "$ETC/env" ]; then
    umask 027
    {
      echo "SCHULAUSFALL_SECRET_KEY=$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
      echo "SCHULAUSFALL_DATA_DIR=$DATA"
      echo "SCHULAUSFALL_KEY_FILE=$ETC/secret.key"
    } > "$ETC/env"
    chown root:schulausfall "$ETC/env"
    chmod 0640 "$ETC/env"
  fi
  if [ ! -f "$ETC/secret.key" ]; then
    "$APP/.venv/bin/python" -c "from schulausfall.crypto import ensure_key; ensure_key('$ETC/secret.key')"
    chown schulausfall:schulausfall "$ETC/secret.key"
    chmod 0600 "$ETC/secret.key"
  fi

  install -m 0644 "$APP/install/schulausfall.service" /etc/systemd/system/schulausfall.service
  cat > /usr/local/bin/update <<'UPD'
#!/usr/bin/env bash
exec bash /opt/schulausfall/install/schulausfall-install.sh update
UPD
  chmod 0755 /usr/local/bin/update

  systemctl daemon-reload
  systemctl enable -q --now schulausfall
  health

  if ! sqlite3 "$DATA/schulausfall.sqlite" "select 1 from app_user where role='eltern' limit 1" | grep -q 1; then
    local pw
    pw=$(python3 -c 'import secrets; print(secrets.token_urlsafe(12))')
    flask_cmd create-user eltern --role eltern --password "$pw" >/dev/null
    echo
    echo "  Anmeldung: Benutzer 'eltern', Passwort '$pw'  (bitte notieren)"
  fi
}

migrate_env() {
  # Abrufzeiten stehen unter Einstellungen; eine alte feste Zeile in der env-Datei entfernen
  sed -i '/^SCHULAUSFALL_FETCH_TIMES=/d' "$ETC/env"
  sed -i '/^SCHULAUSFALL_FETCH_WINDOWS="mo-fr 06:30-13:30\/5; mo-so 14:00-22:00\/30"$/d' "$ETC/env"
}

update_app() {
  [ -d "$APP/.git" ] || { echo "Nicht installiert." >&2; exit 1; }
  if [ -f "$DATA/schulausfall.sqlite" ]; then
    local file
    file="$DATA/backups/schulausfall-$(date +%F-%H%M%S).sqlite"
    msg "Datenbank sichern: $file"
    sqlite3 "$DATA/schulausfall.sqlite" ".backup '$file'"
    chown schulausfall:schulausfall "$file"
    # shellcheck disable=SC2012
    ls -1t "$DATA"/backups/schulausfall-*.sqlite | tail -n +$((KEEP_BACKUPS + 1)) | xargs -r rm -f
  fi
  msg "Neue Version holen"
  git -C "$APP" fetch -q origin "$BRANCH"
  git -C "$APP" reset -q --hard "origin/$BRANCH"
  rm -rf "$APP/build"
  "$APP/.venv/bin/pip" install -q "$APP"
  migrate_env
  install -m 0644 "$APP/install/schulausfall.service" /etc/systemd/system/schulausfall.service
  systemctl daemon-reload
  msg "Dienst neu starten (Datenbank-Migration läuft beim Start)"
  systemctl restart schulausfall
  health
  msg "Version: $("$APP/.venv/bin/pip" show schulausfall | awk '/^Version/{print $2}')"
}

case "${1:-}" in
  install) install_app ;;
  update) update_app ;;
  *) echo "Aufruf: $0 install|update" >&2; exit 2 ;;
esac
