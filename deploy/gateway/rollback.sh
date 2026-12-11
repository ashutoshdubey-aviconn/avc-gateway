#!/bin/sh
# Undo cutover.sh: put the previous code (/home/odroid/wh-project.old) back
# at /home/odroid/gateway-latest-code/wh-project, remove the native units so
# the original /etc/init.d scripts (Celery, runserver, pymodbus) run again,
# and restore the crontab. The optimized code goes back to
# /home/odroid/wh-project.new, so cutover.sh can switch again.
set -eu
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
CUR=/home/odroid/gateway-latest-code/wh-project
NEW=/home/odroid/wh-project.new
OLD=/home/odroid/wh-project.old
UNITS="celery-worker django-runserver pymodbus"

relink_venv() {
    grep -rIl "$2/venv" "$1/venv/bin" 2>/dev/null | while read -r f; do
        sed -i "s|$2/venv|$3/venv|g" "$f"
    done
}

systemctl stop $UNITS 2>/dev/null || true
systemctl disable $UNITS 2>/dev/null || true
for u in asem-mqtt@data asem-mqtt@control asem-api asem-meter; do
    systemctl stop "$u" 2>/dev/null || true
    systemctl disable "$u" 2>/dev/null || true
done
rm -f /etc/systemd/system/celery-worker.service /etc/systemd/system/django-runserver.service \
    /etc/systemd/system/pymodbus.service /etc/systemd/system/asem-mqtt@.service \
    /etc/systemd/system/asem-api.service /etc/systemd/system/asem-meter.service
systemctl daemon-reload

if [ -d "$OLD" ]; then
    [ ! -e "$NEW" ] || { echo "$NEW exists; move it away first" >&2; exit 1; }
    mv "$CUR" "$NEW"
    relink_venv "$NEW" "$CUR" "$NEW"
    mv "$OLD" "$CUR"
    echo "previous code restored at $CUR"
fi

systemctl enable $UNITS 2>/dev/null || true
systemctl start $UNITS

[ ! -f /home/odroid/crontab.before-cutover ] || crontab -u odroid /home/odroid/crontab.before-cutover
# Phase 1 supervision off (the legacy cron checks are back); field meter script back.
systemctl disable --now gateway-watch.timer 2>/dev/null || true
PM=/home/odroid/pymodbus
if [ -f "$PM/openhab_script.py.before-phase1" ]; then
    cp -p "$PM/openhab_script.py.before-phase1" "$PM/openhab_script.py"; systemctl restart pymodbus || true
    echo "field meter script restored"
fi
# Boot tunnel back to autossh.sh, after this script ends (session may run through it).
if [ -f /etc/systemd/system/autossh-tunnel.service ]; then
    systemctl disable autossh-tunnel 2>/dev/null || true
    systemd-run --quiet --on-active=15 --unit=gateway-tunnel-switch /bin/sh -c \
        "systemctl stop autossh-tunnel; rm -f /etc/systemd/system/autossh-tunnel.service; systemctl daemon-reload; runuser -u odroid -- /bin/bash /home/odroid/gateway-latest-code/autossh.sh"
    echo "boot tunnel: back to autossh.sh in 15 s"
fi
# Install history for gateway-version.
ver=$(sed -n "s/^version=//p" "$CUR/VERSION" 2>/dev/null || true); echo "$(date "+%Y-%m-%d %H:%M:%S") rollback to ${ver:-legacy}" >> /home/odroid/gateway-latest-code/versions.log
echo "rolled back to the init.d services (Celery, runserver, pymodbus)"
