#!/bin/sh
# Switch the gateway from Celery/RabbitMQ to the systemd MQTT services.
# Run with sudo AFTER install.sh. Undo with rollback.sh.
#
# Keeps RabbitMQ, PostgreSQL and the old code in place so rollback is instant.
# The pymodbus meter reader, autossh and mosquitto are not touched.
set -eu

[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
BASE=/home/odroid/asem
SRC=$BASE/current/app/deploy/gateway/systemd
[ -x "$BASE/current/venv/bin/python" ] || { echo "run install.sh first" >&2; exit 1; }

install -m 0644 "$SRC/asem-mqtt@.service" "$SRC/asem-api.service" /etc/systemd/system/
systemctl daemon-reload

# 1. The hourly checkCeleryThreads.py job reboots the board when it does not
#    find 2 Celery workers. Disable it first or the gateway reboots hourly.
crontab -u odroid -l > "$BASE/crontab.before-cutover" 2>/dev/null || true
sed -e '/checkCeleryThreads.py/ s/^/#asem-cutover# /' "$BASE/crontab.before-cutover" | crontab -u odroid -

# 2. Stop the old services. Both old and new clients use the same MQTT client
#    ids, so they must never run at the same time.
systemctl stop celery-worker django-runserver 2>/dev/null || true
pkill -u odroid -f 'celery (worker|multi).*-A warehouse' 2>/dev/null || true
pkill -u odroid -f 'manage.py runserver 0:8005' 2>/dev/null || true
systemctl disable celery-worker django-runserver 2>/dev/null || true

# 3. Start the new services.
systemctl enable asem-mqtt@data asem-mqtt@control asem-api
systemctl start asem-mqtt@data asem-mqtt@control asem-api
sleep 5
systemctl --no-pager --lines=0 status asem-mqtt@data asem-mqtt@control asem-api || true
echo "cutover done; rollback: sudo sh $BASE/current/app/deploy/gateway/rollback.sh"
