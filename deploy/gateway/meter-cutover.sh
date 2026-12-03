#!/bin/sh
# Move the pymodbus meter reader from its init.d script to asem-meter.service.
# Run with sudo after cutover.sh. Undo with rollback.sh.
set -eu
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
BASE=/home/odroid/asem
SRC=$BASE/current/app/deploy/gateway/systemd
[ -f "$SRC/asem-meter.service" ] || { echo "missing $SRC/asem-meter.service" >&2; exit 1; }

install -m 0644 "$SRC/asem-meter.service" /etc/systemd/system/
systemctl daemon-reload

# Stop the init.d reader (and any leftover process) so only one reads the port.
systemctl stop pymodbus 2>/dev/null || true
pkill -u odroid -f 'openhab_script.py' 2>/dev/null || true
systemctl disable pymodbus 2>/dev/null || true

systemctl enable asem-meter
systemctl start asem-meter
sleep 3
systemctl --no-pager --lines=0 status asem-meter || true

# pymodbus_service_check.py reboots the board when the log goes quiet for an
# hour. Report (do not change) any root cron entry that still runs it.
if crontab -l 2>/dev/null | grep -v '^#' | grep -q pymodbus_service_check; then
    echo "NOTE: root crontab still runs pymodbus_service_check.py (reboots the board)."
fi
echo "meter cutover done; rollback: sudo sh $BASE/current/app/deploy/gateway/rollback.sh"
