#!/bin/sh
# Phase 1 (N2+) system settings, called by cutover.sh; safe to run again.
#   RabbitMQ: consumer_timeout off, retry a failed start, then reset the
#             database automatically (rabbitmq-reset.service).
#   PostgreSQL: crash-safe settings, parallel query off, localhost only;
#             nightly pg_dump (gateway-pgdump.timer, 7 days kept).
# rollback.sh leaves these in place: they help the legacy code as well.
set -eu
[ "$(id -u)" -eq 0 ] || { echo "run with sudo" >&2; exit 1; }
G=$(cd "$(dirname "$0")" && pwd)

# RabbitMQ
if [ -f /etc/rabbitmq/advanced.config ] && ! cmp -s "$G/rabbitmq/advanced.config" /etc/rabbitmq/advanced.config; then
    cp -p /etc/rabbitmq/advanced.config "/etc/rabbitmq/advanced.config.before-gateway-$(date +%Y%m%d%H%M%S)"
fi
install -m 0644 "$G/rabbitmq/advanced.config" /etc/rabbitmq/advanced.config
install -d /etc/systemd/system/rabbitmq-server.service.d
install -m 0644 "$G/systemd/rabbitmq-server.service.d/gateway.conf" /etc/systemd/system/rabbitmq-server.service.d/gateway.conf
install -m 0644 "$G/systemd/rabbitmq-reset.service" /etc/systemd/system/rabbitmq-reset.service

# PostgreSQL
PGV=$(ls /etc/postgresql 2>/dev/null | sort -n | tail -1)
[ -n "$PGV" ] || { echo "PostgreSQL not found in /etc/postgresql" >&2; exit 1; }
PGC=/etc/postgresql/$PGV/main
grep -q "^include_dir = 'conf.d'" "$PGC/postgresql.conf" || { echo "$PGC/postgresql.conf has no include_dir 'conf.d'" >&2; exit 1; }
install -d -o postgres -g postgres "$PGC/conf.d"
install -m 0644 -o postgres -g postgres "$G/postgresql/gateway.conf" "$PGC/conf.d/gateway.conf"
install -m 0644 "$G/systemd/gateway-pgdump.service" /etc/systemd/system/gateway-pgdump.service
install -m 0644 "$G/systemd/gateway-pgdump.timer" /etc/systemd/system/gateway-pgdump.timer

systemctl daemon-reload
systemctl restart rabbitmq-server
systemctl restart "postgresql@$PGV-main"
systemctl enable --now gateway-pgdump.timer
echo "consumer_timeout: $(rabbitmqctl eval 'application:get_env(rabbit, consumer_timeout).' 2>/dev/null)"
echo "postgres: $(runuser -u postgres -- psql -Atc "select string_agg(name||'='||setting, ' ') from pg_settings where name in ('max_parallel_workers_per_gather','fsync','full_page_writes','listen_addresses','max_connections')")"
