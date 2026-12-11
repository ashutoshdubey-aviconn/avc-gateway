#!/bin/sh
# Replace /home/odroid/gateway-latest-code/wh-project with the optimized code
# prepared by install.sh in /home/odroid/wh-project.new, and run it with
# systemd units that keep the ORIGINAL service names:
#   celery-worker     Celery worker: mqtt_client1 on queue1, mqtt_client2 on queue2
#   django-runserver  HTTP API, gunicorn on 127.0.0.1:8005
#   pymodbus          Modbus meter reader, restarted when it stops
# The previous wh-project is moved to /home/odroid/wh-project.old for
# rollback.sh. A unit in /etc/systemd/system takes precedence over the
# /etc/init.d script of the same name; the init.d scripts stay on disk.
# RabbitMQ and PostgreSQL get the Phase 1 settings (phase1-system.sh);
# mosquitto and autossh are not touched.
set -eu
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
CUR=/home/odroid/gateway-latest-code/wh-project
NEW=/home/odroid/wh-project.new
OLD=/home/odroid/wh-project.old
INTERIM=/home/odroid/asem          # earlier bench install, read once
UNITS="celery-worker django-runserver pymodbus"

relink_venv() {  # venv scripts hold their absolute path; rewrite it after a move
    grep -rIl "$2/venv" "$1/venv/bin" 2>/dev/null | while read -r f; do
        sed -i "s|$2/venv|$3/venv|g" "$f"
    done
}

# Either a new version waits in $NEW, or the optimized code is already in
# wh-project (copied there by hand) and only the services need switching.
if [ -d "$NEW" ]; then
    SWAP=1; SRC_CODE=$NEW
    [ -x "$NEW/venv/bin/python" ] || { echo "$NEW not ready: run install.sh first" >&2; exit 1; }
    [ ! -e "$OLD" ] || { echo "$OLD exists (previous version kept for rollback); delete it first" >&2; exit 1; }
elif [ -x "$CUR/venv/bin/python" ] && [ -f "$CUR/deploy/gateway/cutover.sh" ]; then
    SWAP=0; SRC_CODE=$CUR
    echo "optimized code already in $CUR; switching services only"
else
    echo "nothing to switch: put the code in $NEW and run install.sh" >&2; exit 1
fi
for u in $UNITS; do [ -f "$SRC_CODE/deploy/gateway/systemd/$u.service" ] || { echo "missing $u.service" >&2; exit 1; }; done

# 1. The hourly checkCeleryThreads.py job reboots the board when it does not
#    find 2 Celery workers. Disable it; keep the very first crontab as backup.
BACKUP=/home/odroid/crontab.before-cutover
if [ ! -f "$BACKUP" ]; then
    if [ -f "$INTERIM/crontab.before-cutover" ]; then cp -p "$INTERIM/crontab.before-cutover" "$BACKUP"
    else crontab -u odroid -l > "$BACKUP" 2>/dev/null || true
    fi
fi
crontab -u odroid -l 2>/dev/null | sed -e '/^[^#].*checkCeleryThreads.py/ s/^/#asem-cutover# /' | crontab -u odroid -

# 2. Stop everything that uses wh-project (and interim asem-* bench units).
for u in asem-mqtt@data asem-mqtt@control asem-api asem-meter; do
    systemctl stop "$u" 2>/dev/null || true
    systemctl disable "$u" 2>/dev/null || true
done
rm -f /etc/systemd/system/asem-mqtt@.service /etc/systemd/system/asem-api.service /etc/systemd/system/asem-meter.service
systemctl stop $UNITS 2>/dev/null || true
pkill -u odroid -f 'celery (worker|multi).*-A warehouse' 2>/dev/null || true
pkill -u odroid -f 'manage.py runserver 0:8005' 2>/dev/null || true
pkill -u odroid -f 'openhab_script.py' 2>/dev/null || true

# 3. Swap the code.
if [ "$SWAP" = 1 ]; then
    mv "$CUR" "$OLD"
    mv "$NEW" "$CUR"
    relink_venv "$CUR" "$NEW" "$CUR"
    echo "wh-project replaced; previous code in $OLD"
fi

# 4. Database: carry it over from the version just replaced, or (once) from
#    the interim bench install, whose database was live until step 2.
SRC_DB=""
if [ "$SWAP" = 1 ] && [ -f "$OLD/db.sqlite3" ]; then SRC_DB="$OLD/db.sqlite3"
elif [ -f "$INTERIM/data/db.sqlite3" ] && [ ! -f "$INTERIM/.moved-to-wh-project" ]; then
    SRC_DB="$INTERIM/data/db.sqlite3"
fi
if [ -n "$SRC_DB" ]; then
    "$CUR/venv/bin/python" - "$SRC_DB" "$CUR/db.sqlite3" <<'PYEOF'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1]); dst = sqlite3.connect(sys.argv[2])
src.backup(dst); dst.close(); src.close()
PYEOF
    echo "database copied from $SRC_DB"
    [ "$SRC_DB" != "$INTERIM/data/db.sqlite3" ] || touch "$INTERIM/.moved-to-wh-project"
fi
chown -R odroid:odroid "$CUR"
# Phase 1 RabbitMQ / PostgreSQL settings (restarts both while the units are stopped).
sh "$CUR/deploy/gateway/phase1-system.sh"
# PostgreSQL (Phase 1 keeps it): dump the database before the migrations change
# the schema, so rollback.sh users can restore it if the old code needs it.
if grep -q '^DB_ENGINE=postgresql' "$CUR/.env"; then
    env_get() { sed -n "s/^$1=//p" "$CUR/.env" | tail -1; }   # read, never source: passwords may hold shell characters
    DUMP=/home/odroid/gateway-latest-code/db-before-cutover.dump
    (umask 077; runuser -u odroid -- env PGPASSWORD="$(env_get DB_PASSWORD)" pg_dump -Fc \
        -h "$(env_get DB_HOST)" -p "$(env_get DB_PORT)" -U "$(env_get DB_USER)" -f "$DUMP" "$(env_get DB_NAME)") \
        || { echo "pg_dump failed; not migrating" >&2; exit 1; }
    echo "database dumped to $DUMP (restore: pg_restore --clean -d <db> $DUMP)"
fi
runuser -u odroid -- sh -c "cd '$CUR' && venv/bin/python manage.py migrate --noinput" | tail -1

# 5. Install the units under the original names and start them.
for u in $UNITS; do install -m 0644 "$CUR/deploy/gateway/systemd/$u.service" /etc/systemd/system/; done
systemctl daemon-reload
systemctl enable $UNITS
systemctl restart $UNITS
sleep 5
systemctl --no-pager --lines=0 status $UNITS || true
# Install history for gateway-version.
ver=$(sed -n "s/^version=//p" "$CUR/VERSION" 2>/dev/null || true); echo "$(date "+%Y-%m-%d %H:%M:%S") cutover to ${ver:-optimized (no VERSION)}" >> /home/odroid/gateway-latest-code/versions.log
echo "cutover done; rollback: sudo sh $CUR/deploy/gateway/rollback.sh"
