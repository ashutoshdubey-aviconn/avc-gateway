#!/bin/sh
# Phase 1 (N2+) system settings, called by cutover.sh; safe to run again.
# rollback.sh leaves these in place (they help the legacy code as well),
# except the supervision timer and the tunnel unit, which it turns off.
#   RabbitMQ    consumer_timeout off; retry a failed start, then reset the
#               database automatically (rabbitmq-reset.service)
#   PostgreSQL  crash-safe settings, no parallel query, localhost only;
#               nightly pg_dump (gateway-pgdump.timer, 7 days kept)
#   mosquitto   persistence on; the bridge keeps unsent messages while the
#               cloud link is down (local_cleansession false)
#   security    sudoers rule (no passwords in scripts), SSH key-only,
#               fail2ban for the LAN side
#   field       supervision timer (gateway-watch), RS485 fixed names,
#               hardware watchdog, journal cap, log rotation
set -eu
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
G=$(cd "$(dirname "$0")" && pwd)
STAMP=$(date +%Y%m%d%H%M%S)
keep() { [ ! -f "$1" ] || cp -p "$1" "$1.before-phase1-$STAMP"; }   # backup before a change
put() {  # put <src> <dst> [mode]: install only when different, backup first
    if ! cmp -s "$1" "$2"; then keep "$2"; install -m "${3:-0644}" "$1" "$2"; echo "  installed $2"; fi
}

echo "== RabbitMQ"
put "$G/rabbitmq/advanced.config" /etc/rabbitmq/advanced.config
install -d /etc/systemd/system/rabbitmq-server.service.d
put "$G/systemd/rabbitmq-server.service.d/gateway.conf" /etc/systemd/system/rabbitmq-server.service.d/gateway.conf
put "$G/systemd/rabbitmq-reset.service" /etc/systemd/system/rabbitmq-reset.service
# The legacy cron check deleted the Mnesia directory whenever RabbitMQ was not
# "running" (also while it was just starting); rabbitmq-reset replaces it.
if crontab -u root -l >/dev/null 2>&1; then
    crontab -u root -l > "/root/crontab.before-phase1-$STAMP"
    crontab -u root -l | sed -E '/^[^#].*(rabbitmq_health_check|pymodbus_service_check)/ s/^/#phase1# /' | crontab -u root -
fi

echo "== PostgreSQL"
PGV=$(ls /etc/postgresql 2>/dev/null | sort -n | tail -1)
[ -n "$PGV" ] || { echo "PostgreSQL not found in /etc/postgresql" >&2; exit 1; }
PGC=/etc/postgresql/$PGV/main
grep -q "^include_dir = 'conf.d'" "$PGC/postgresql.conf" || { echo "$PGC/postgresql.conf has no include_dir 'conf.d'" >&2; exit 1; }
install -d -o postgres -g postgres "$PGC/conf.d"
put "$G/postgresql/gateway.conf" "$PGC/conf.d/gateway.conf"
chown postgres:postgres "$PGC/conf.d/gateway.conf"
put "$G/systemd/gateway-pgdump.service" /etc/systemd/system/gateway-pgdump.service
put "$G/systemd/gateway-pgdump.timer" /etc/systemd/system/gateway-pgdump.timer

echo "== mosquitto"
MC=/etc/mosquitto/mosquitto.conf
if [ -f "$MC" ]; then
    cp -p "$MC" "$MC.tmp"
    sed -i -E 's/^persistence +false/persistence true/; s/^autosave_interval +[0-9]+/autosave_interval 300/' "$MC.tmp"
    grep -q '^persistence true' "$MC.tmp" || sed -i '1i persistence true' "$MC.tmp"
    grep -q '^persistence_location' "$MC.tmp" || sed -i '/^persistence true/a persistence_location /var/lib/mosquitto/' "$MC.tmp"
    grep -q '^max_queued_messages' "$MC.tmp" || sed -i '/^persistence true/a max_queued_messages 20000' "$MC.tmp"
    # Bridge: the remote side stays clean (no replay of old server commands),
    # the local side keeps QoS 1 messages queued while the link is down.
    if grep -q '^connection ' "$MC.tmp" && ! grep -q '^local_cleansession' "$MC.tmp"; then
        if grep -q '^cleansession' "$MC.tmp"; then sed -i '/^cleansession/a local_cleansession false' "$MC.tmp"
        else sed -i '/^connection /a local_cleansession false' "$MC.tmp"; fi
    fi
    if cmp -s "$MC" "$MC.tmp"; then rm -f "$MC.tmp"; else keep "$MC"; mv "$MC.tmp" "$MC"; echo "  updated $MC"; MQ_RESTART=1; fi
    install -d -o mosquitto -g mosquitto /var/lib/mosquitto 2>/dev/null || install -d /var/lib/mosquitto
fi

echo "== sudo, SSH, fail2ban"
install -d -m 0750 /etc/sudoers.d
cp "$G/security/sudoers-gateway" /tmp/sudoers-gateway.$$
if visudo -cf /tmp/sudoers-gateway.$$ >/dev/null; then put /tmp/sudoers-gateway.$$ /etc/sudoers.d/gateway 0440; fi
rm -f /tmp/sudoers-gateway.$$
# Passwords piped into sudo in the legacy scripts: use the sudoers rule instead.
for f in /home/odroid/shell_scripts/*.py /home/odroid/shell_scripts/*.sh /home/odroid/gateway-latest-code/*.py /home/odroid/gateway-latest-code/*.sh; do
    [ -f "$f" ] || continue
    if grep -qE 'echo [^|]*\| *sudo -S' "$f"; then
        keep "$f"; sed -i -E 's/echo [^|]*\| *sudo -S /sudo -n /g' "$f"; echo "  no password in $f"
    fi
done
install -d /etc/ssh/sshd_config.d
cp "$G/security/sshd-gateway.conf" /tmp/sshd-gateway.$$
if [ -s /home/odroid/.ssh/authorized_keys ]; then
    echo "PasswordAuthentication no" >> /tmp/sshd-gateway.$$
else
    echo "  WARNING: odroid has no SSH key (/home/odroid/.ssh/authorized_keys); password login kept"
fi
[ -s /root/.ssh/authorized_keys ] || echo "  WARNING: root has no SSH key; root login is now key-only, so root cannot log in until one is added"
put /tmp/sshd-gateway.$$ /etc/ssh/sshd_config.d/gateway.conf
rm -f /tmp/sshd-gateway.$$
if sshd -t; then systemctl reload ssh; else
    echo "  sshd config test failed; gateway.conf removed" >&2; rm -f /etc/ssh/sshd_config.d/gateway.conf; systemctl reload ssh
fi
if ! command -v fail2ban-client >/dev/null 2>&1; then
    DEBIAN_FRONTEND=noninteractive apt-get install -y -q fail2ban >/dev/null 2>&1 \
        || echo "  WARNING: fail2ban not installed (no package / no internet)"
fi
if command -v fail2ban-client >/dev/null 2>&1; then
    put "$G/security/fail2ban-gateway.conf" /etc/fail2ban/jail.d/gateway.conf
    systemctl enable fail2ban >/dev/null 2>&1; systemctl restart fail2ban
fi

echo "== supervision, RS485, watchdog, logs"
put "$G/bin/gateway-watch" /usr/local/bin/gateway-watch 0755
put "$G/bin/gateway-rs485" /usr/local/bin/gateway-rs485 0755
put "$G/systemd/gateway-watch.service" /etc/systemd/system/gateway-watch.service
put "$G/systemd/gateway-watch.timer" /etc/systemd/system/gateway-watch.timer
put "$G/udev/99-gateway-rs485.rules" /etc/udev/rules.d/99-gateway-rs485.rules
udevadm control --reload 2>/dev/null || true
install -d /etc/systemd/system.conf.d /etc/systemd/journald.conf.d
put "$G/systemd/system.conf.d/gateway-watchdog.conf" /etc/systemd/system.conf.d/gateway-watchdog.conf
put "$G/systemd/journald.conf.d/gateway.conf" /etc/systemd/journald.conf.d/gateway.conf
put "$G/logrotate/gateway" /etc/logrotate.d/gateway
logrotate -d /etc/logrotate.d/gateway >/dev/null 2>&1 || echo "  WARNING: logrotate test of /etc/logrotate.d/gateway failed"

systemctl daemon-reload
systemctl daemon-reexec          # picks up the hardware watchdog setting
systemctl restart systemd-journald
systemctl restart rabbitmq-server
systemctl restart "postgresql@$PGV-main"
if [ -n "${MQ_RESTART:-}" ]; then
    systemctl restart mosquitto || true; sleep 3
    if [ "$(systemctl is-active mosquitto)" != active ]; then
        echo "  mosquitto did not start with the new settings; old config restored" >&2
        cp -p "$(ls -t "$MC".before-phase1-* | head -1)" "$MC"; systemctl restart mosquitto
    fi
fi
systemctl enable --now gateway-pgdump.timer gateway-watch.timer >/dev/null 2>&1
echo "consumer_timeout: $(rabbitmqctl eval 'application:get_env(rabbit, consumer_timeout).' 2>/dev/null)"
echo "postgres: $(runuser -u postgres -- psql -Atc "select string_agg(name||'='||setting, ' ') from pg_settings where name in ('max_parallel_workers_per_gather','fsync','full_page_writes','listen_addresses','max_connections')")"
echo "watchdog: $(systemctl show -p RuntimeWatchdogUSec --value)"
