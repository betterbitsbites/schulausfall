#!/usr/bin/env bash
# Schulausfall – Proxmox-LXC anlegen oder aktualisieren.
# Auf dem Proxmox-Host als root:
#   bash -c "$(curl -fsSL https://raw.githubusercontent.com/betterbitsbites/schulausfall/main/ct/schulausfall.sh)"
set -euo pipefail

APP="Schulausfall"
TAG="schulausfall"
REPO=https://github.com/betterbitsbites/schulausfall.git
BRANCH=main

msg()  { printf '\e[1;34m»\e[0m %s\n' "$*"; }
die()  { printf '\e[1;31m✗\e[0m %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || die "Bitte als root auf dem Proxmox-Host ausführen."
command -v pct >/dev/null || die "pct nicht gefunden – ist das ein Proxmox-Host?"
command -v whiptail >/dev/null || die "whiptail fehlt (apt install whiptail)."

find_ct() {
  local id
  for id in $(pct list | awk 'NR>1 {print $1}'); do
    if grep -Eq "^tags:.*(^|[;, ])${TAG}([;, ]|$)" <<<"$(pct config "$id")"; then
      echo "$id"; return 0
    fi
  done
  return 1
}

update_ct() {
  local id=$1
  whiptail --title "$APP" --yesno "Container $id gefunden.\n\nAuf die neueste Version aktualisieren?\n(Die Datenbank wird vorher gesichert.)" 12 60 || exit 0
  [ "$(pct status "$id" | awk '{print $2}')" = running ] || { msg "Container $id starten"; pct start "$id"; sleep 5; }
  msg "Container $id: Verbindung zu github.com prüfen"
  pct exec "$id" -- timeout 20 git ls-remote -q "$REPO" HEAD >/dev/null \
    || die "Container $id erreicht github.com nicht. Test: pct exec $id -- curl -sI -m 10 https://github.com"
  msg "Container $id: neue Version holen"
  # shellcheck disable=SC2016
  pct exec "$id" -- bash -c 'git -C /opt/schulausfall -c http.lowSpeedLimit=1000 -c http.lowSpeedTime=30 fetch origin "$0" && git -C /opt/schulausfall reset -q --hard "origin/$0" && bash /opt/schulausfall/install/schulausfall-install.sh update' "$BRANCH"
  msg "Fertig: http://$(ct_ip "$id"):8080"
}

ct_ip() {
  pct exec "$1" -- hostname -I 2>/dev/null | awk '{print $1}'
}

first_storage() {  # $1 = content type
  pvesm status -content "$1" 2>/dev/null | awk 'NR>1 && $3=="active" {print $1; exit}'
}

create_ct() {
  local ctid hostname storage tstorage bridge vlan ip ram disk cores template net
  ctid=$(pvesh get /cluster/nextid)
  hostname=schulausfall
  storage=$(first_storage rootdir)
  tstorage=$(first_storage vztmpl)
  bridge=vmbr0
  vlan=""
  ip=dhcp
  ram=512
  disk=4
  cores=1
  [ -n "$storage" ] || die "Kein Storage für Container gefunden."
  [ -n "$tstorage" ] || die "Kein Storage für Templates gefunden."

  vlan=$(whiptail --title "$APP" --inputbox "VLAN-Tag für den Container (leer = kein VLAN)" 9 60 "" 3>&1 1>&2 2>&3) || exit 0
  if [ -n "$vlan" ] && ! [[ "$vlan" =~ ^[0-9]+$ && "$vlan" -ge 1 && "$vlan" -le 4094 ]]; then
    die "Ungültiger VLAN-Tag: $vlan"
  fi
  if whiptail --title "$APP" --yes-button "Standard" --no-button "Erweitert" --yesno \
      "Neuen Container anlegen?\n\nStandard: ID $ctid, $hostname, $storage, $bridge${vlan:+ VLAN $vlan}, DHCP,\n${ram} MB RAM, ${disk} GB Disk, $cores Core" 13 64; then
    :
  else
    ctid=$(whiptail --inputbox "Container-ID" 8 50 "$ctid" 3>&1 1>&2 2>&3) || exit 0
    hostname=$(whiptail --inputbox "Hostname" 8 50 "$hostname" 3>&1 1>&2 2>&3) || exit 0
    storage=$(whiptail --inputbox "Storage (rootdir)" 8 50 "$storage" 3>&1 1>&2 2>&3) || exit 0
    bridge=$(whiptail --inputbox "Bridge" 8 50 "$bridge" 3>&1 1>&2 2>&3) || exit 0
    ip=$(whiptail --inputbox "IP: 'dhcp' oder z. B. 192.168.1.50/24" 8 60 "$ip" 3>&1 1>&2 2>&3) || exit 0
    if [ "$ip" != dhcp ]; then
      local gw
      gw=$(whiptail --inputbox "Gateway" 8 50 "" 3>&1 1>&2 2>&3) || exit 0
      ip="$ip,gw=$gw"
    fi
    ram=$(whiptail --inputbox "RAM (MB)" 8 50 "$ram" 3>&1 1>&2 2>&3) || exit 0
    disk=$(whiptail --inputbox "Disk (GB)" 8 50 "$disk" 3>&1 1>&2 2>&3) || exit 0
  fi

  local arch
  arch=$(dpkg --print-architecture)
  msg "Debian-Template suchen ($arch)"
  pveam update >/dev/null || true
  template=$(pveam available --section system | awk '{print $2}' | { grep -E "^debian-13-standard_.*_${arch}\\." || true; } | sort -V | tail -1)
  [ -n "$template" ] || template=$(pveam available --section system | awk '{print $2}' | { grep -E "^debian-12-standard_.*_${arch}\\." || true; } | sort -V | tail -1)
  [ -n "$template" ] || die "Kein Debian-Template gefunden."
  if ! grep -q "$template" <<<"$(pveam list "$tstorage")"; then
    msg "Template laden: $template"
    pveam download "$tstorage" "$template" >/dev/null
  fi

  net="name=eth0,bridge=$bridge,ip=$ip${vlan:+,tag=$vlan}"
  msg "Container $ctid anlegen"
  pct create "$ctid" "$tstorage:vztmpl/$template" \
    --hostname "$hostname" --cores "$cores" --memory "$ram" --swap 512 \
    --rootfs "$storage:$disk" --net0 "$net" \
    --arch "$arch" --unprivileged 1 --features nesting=1 --onboot 1 --tags "$TAG" \
    --description "Schulausfall - Vertretungsplan-Tracker. Update: Skript erneut auf dem Host ausfuehren." >/dev/null
  pct start "$ctid" || die "Container $ctid startet nicht. Diagnose: pct start $ctid --debug"

  msg "Auf Netzwerk warten"
  for _ in $(seq 1 60); do
    pct exec "$ctid" -- getent hosts github.com >/dev/null 2>&1 && break
    sleep 2
  done
  pct exec "$ctid" -- getent hosts github.com >/dev/null 2>&1 || die "Container hat kein Netzwerk/DNS."

  msg "Installation im Container"
  # shellcheck disable=SC2016
  pct exec "$ctid" -- bash -c 'export DEBIAN_FRONTEND=noninteractive; apt-get update -qq && apt-get install -y -qq git ca-certificates >/dev/null && git clone -q --branch "$1" "$0" /opt/schulausfall && bash /opt/schulausfall/install/schulausfall-install.sh install' "$REPO" "$BRANCH"

  echo
  msg "Fertig: http://$(ct_ip "$ctid"):8080"
  msg "Später aktualisieren: dieses Skript erneut ausführen."
}

if id=$(find_ct); then
  update_ct "$id"
else
  create_ct
fi
