#!/bin/sh
# Undo cutover.sh: stop the new services and restart Celery + runserver.
set -eu
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
BASE=/home/odroid/asem

systemctl stop asem-mqtt@data asem-mqtt@control asem-api 2>/dev/null || true
systemctl disable asem-mqtt@data asem-mqtt@control asem-api 2>/dev/null || true

systemctl enable celery-worker django-runserver 2>/dev/null || true
systemctl start celery-worker django-runserver

if [ -f "$BASE/crontab.before-cutover" ]; then
    crontab -u odroid "$BASE/crontab.before-cutover"
fi
echo "rolled back to Celery services"
