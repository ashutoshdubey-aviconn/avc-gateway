#!/bin/sh
# Gateway inventory (Phase 0 of docs/gateway-modernization-plan.md).
#
# Read-only: changes nothing, prints no passwords. POSIX sh so it runs on
# Ubuntu 16.04 / 18.04 / 22.04 on ODROID-N2+, XU4 and C1+.
#
# Usage on a gateway:
#   sh gateway_inventory.sh > inventory-$(hostname).txt
# Some fields (hwclock, listening process names) need root; run with sudo for full output.

APP_DIR="${APP_DIR:-/home/odroid/gateway-latest-code/wh-project}"

kv() { printf '%s=%s\n' "$1" "$2"; }
first_line() { head -n 1 2>/dev/null | tr -d '\0'; }
have() { command -v "$1" >/dev/null 2>&1; }

section() { printf '\n## %s\n' "$1"; }

section "identity"
kv hostname "$(hostname 2>/dev/null)"
kv date_utc "$(date -u '+%Y-%m-%dT%H:%M:%SZ')"
kv model "$(cat /proc/device-tree/model 2>/dev/null | tr -d '\0' || true)"
kv cpu_hardware "$(grep -m1 -i '^Hardware' /proc/cpuinfo 2>/dev/null | cut -d: -f2- | sed 's/^ *//')"
kv arch "$(uname -m)"
kv cpu_count "$(grep -c '^processor' /proc/cpuinfo 2>/dev/null)"
kv kernel "$(uname -r)"
kv os "$(. /etc/os-release 2>/dev/null && printf '%s' "$PRETTY_NAME")"
kv glibc "$(ldd --version 2>/dev/null | first_line)"
kv uptime "$(cut -d' ' -f1 /proc/uptime 2>/dev/null)s"

section "runtime"
kv python3 "$(python3 --version 2>&1)"
kv systemd "$(systemctl --version 2>/dev/null | first_line)"
kv openssl "$(openssl version 2>/dev/null)"
kv sqlite3_cli "$(sqlite3 --version 2>/dev/null | cut -d' ' -f1)"
kv psql "$(psql --version 2>/dev/null)"
kv mosquitto "$(mosquitto -h 2>/dev/null | first_line)"

section "memory"
free -m 2>/dev/null
kv swap_devices "$(tail -n +2 /proc/swaps 2>/dev/null | awk '{print $1":"$3"kB"}' | tr '\n' ' ')"
printf 'top_rss_processes (kB, command):\n'
ps -eo rss=,comm= --sort=-rss 2>/dev/null | head -n 15

section "storage"
df -hP / /var/lib 2>/dev/null
for dev in /sys/block/mmcblk*; do
    [ -e "$dev" ] || continue
    name=$(basename "$dev")
    case "$name" in *boot*|*rpmb*) continue ;; esac
    if [ -e "/sys/block/${name}boot0" ]; then type=eMMC; else type=SD; fi
    life=""
    [ -r "$dev/device/life_time" ] && life=$(cat "$dev/device/life_time" 2>/dev/null)
    kv "block_$name" "type=$type size=$(($(cat "$dev/size") / 2048))MB life_time=${life:-n/a}"
done
kv root_mount_opts "$(awk '$2=="/" {print $4}' /proc/mounts | first_line)"
kv postgres_data_size "$(du -sh /var/lib/postgresql 2>/dev/null | cut -f1)"
kv app_logs_size "$(du -sh "$APP_DIR/logs" 2>/dev/null | cut -f1)"

section "time"
kv rtc_present "$([ -e /sys/class/rtc/rtc0 ] && echo yes || echo no)"
kv rtc_time "$(cat /sys/class/rtc/rtc0/date /sys/class/rtc/rtc0/time 2>/dev/null | tr '\n' ' ')"
if have timedatectl; then
    timedatectl 2>/dev/null | grep -iE 'synchronized|NTP|RTC time|Time zone'
fi

section "health"
for z in /sys/class/thermal/thermal_zone*; do
    [ -r "$z/temp" ] || continue
    trips=$(cat "$z"/trip_point_*_temp 2>/dev/null | tr '\n' ',')
    kv "$(basename "$z")" "type=$(cat "$z/type" 2>/dev/null) temp=$(cat "$z/temp") trips=${trips}"
done
kv watchdog_device "$([ -e /dev/watchdog ] && echo yes || echo no)"
kv load_avg "$(cut -d' ' -f1-3 /proc/loadavg)"

section "services"
for s in mosquitto rabbitmq-server postgresql redis-server celery-worker django-runserver pymodbus autowifi openhab openhab2 celery celeryd gunicorn autossh; do
    if have systemctl; then
        state=$(systemctl is-active "$s" 2>/dev/null)
        enabled=$(systemctl is-enabled "$s" 2>/dev/null)
        kv "service_$s" "active=${state:-unknown} enabled=${enabled:-unknown}"
    fi
done
printf 'app_processes:\n'
ps -eo pid=,rss=,args= 2>/dev/null | grep -E 'manage.py|celery|gunicorn|pymodbus|openhab|mosquitto|beam.smp|postgres:' | grep -v grep | cut -c1-200
printf 'listening_tcp:\n'
if have ss; then ss -ltnp 2>/dev/null; elif have netstat; then netstat -ltnp 2>/dev/null; fi
printf 'custom_units:\n'
grep -lE 'manage.py|celery|django-server|wh-project' /etc/systemd/system/*.service 2>/dev/null
printf 'crontab_entries:\n'
crontab -l 2>/dev/null | grep -vE '^\s*(#|$)'
[ -r /etc/rc.local ] && grep -nE 'manage.py|celery|django-server|python' /etc/rc.local

section "mqtt bridge (no credentials)"
for f in /etc/mosquitto/mosquitto.conf /etc/mosquitto/conf.d/*.conf; do
    [ -r "$f" ] || continue
    printf -- '-- %s\n' "$f"
    grep -iE '^\s*(port|listener|connection|address|topic|cleansession|persistence|persistence_location|queue_qos0_messages|max_queued_messages|bridge_protocol_version|try_private|restart_timeout|autosave_interval)\b' "$f"
done

section "provisioning"
# Literal placeholders mean the gateway was never provisioned.
for f in /etc/mosquitto/mosquitto.conf /home/odroid/pymodbus/openhab_script.py; do
    [ -r "$f" ] || continue
    if grep -q '\$siteId' "$f"; then kv "placeholder_$(basename "$f")" "unprovisioned"; else kv "placeholder_$(basename "$f")" "ok"; fi
done
kv modbus_serial_ports "$(ls /dev/ttyUSB* /dev/ttyACM* 2>/dev/null | tr '\n' ' ')"

section "application"
kv app_dir "$APP_DIR"
if [ -d "$APP_DIR/.git" ] && have git; then
    kv app_branch "$(git -C "$APP_DIR" rev-parse --abbrev-ref HEAD 2>/dev/null)"
    kv app_commit "$(git -C "$APP_DIR" log -1 --format='%h %cd %s' --date=short 2>/dev/null)"
    kv app_dirty_files "$(git -C "$APP_DIR" status --porcelain 2>/dev/null | wc -l)"
fi
[ -f "$APP_DIR/warehouse/wareApp/tasks.py" ] && kv app_layout "legacy (warehouse/wareApp)" && kv legacy_tasks_md5 "$(md5sum "$APP_DIR/warehouse/wareApp/tasks.py" | cut -d' ' -f1)"
[ -d "$APP_DIR/wareApp" ] && kv app_layout "new (wareApp)"
kv django_version "$("$APP_DIR/venv/bin/python" -c 'import django; print(django.get_version())' 2>/dev/null)"
kv venv_python "$("$APP_DIR/venv/bin/python" --version 2>&1)"
