#!/bin/sh
# Write this gateway's site id and home gateway id into the mosquitto bridge
# and the Modbus meter reader, replacing the $siteId / $hgwId placeholders.
# Run with sudo after `manage.py provision_gateway`. Keeps timestamped backups.
#
#   sudo sh configure-site.sh <site-id> <hgw-id>
set -eu
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
SITE=${1:?usage: configure-site.sh <site-id> <hgw-id>}
HGW=${2:?usage: configure-site.sh <site-id> <hgw-id>}
echo "$SITE" | grep -qE '^[0-9]+$' || { echo "bad site id: $SITE" >&2; exit 1; }
echo "$HGW" | grep -qE '^[A-Za-z0-9_]+$' || { echo "bad hgw id: $HGW" >&2; exit 1; }

CONF=/etc/mosquitto/mosquitto.conf
METER=/home/odroid/pymodbus/openhab_script.py
TS=$(date +%Y%m%d%H%M%S)

replace() {  # file, owner
    f=$1
    if ! grep -qE '\$siteId|\$hgwId|^connection hgwId$' "$f"; then
        echo "$f: no placeholders (already configured?), left unchanged"
        return 0
    fi
    cp -p "$f" "$f.before-site.$TS"
    sed -i -e "s/\\\$siteId/$SITE/g" -e "s/\\\$hgwId/$HGW/g" -e "s/^connection hgwId\$/connection $HGW/" "$f"
    echo "$f: configured (backup $f.before-site.$TS)"
}

replace "$CONF"
replace "$METER"

echo "-- bridge settings now:"
grep -E '^(connection|address|topic) ' "$CONF"
echo "-- meter topic now:"
grep -n 'out/{}/localstate' "$METER"

systemctl restart mosquitto
systemctl restart pymodbus
# MQTT clients reconnect to the restarted broker by themselves; restart anyway
# so they start clean against the configured site.
systemctl restart celery-worker
sleep 5
systemctl is-active mosquitto pymodbus celery-worker
echo "undo: restore the .before-site.$TS backups, then restart mosquitto and pymodbus"
