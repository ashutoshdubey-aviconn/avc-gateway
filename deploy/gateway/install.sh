#!/bin/sh
# Prepare the optimized code in /home/odroid/wh-project.new. Run as odroid,
# no sudo. Starts nothing; cutover.sh then replaces
# /home/odroid/gateway-latest-code/wh-project with it.
#
#   sh /home/odroid/wh-project.new/deploy/gateway/install.sh
#
# wh-project afterwards holds only: manage.py, warehouse/, wareApp/, venv/,
# .env (this gateway's settings), db.sqlite3, logs/, the provisioning
# scripts and deploy/gateway (service files and these scripts).
set -eu

STAGE=$(cd "$(dirname "$0")/../.." && pwd)
TARGET=/home/odroid/gateway-latest-code/wh-project
PY=${PYTHON:-python3}   # N2+: system Python 3.10. XU4/C1+: bundled Python 3.12 (later)

[ -f "$STAGE/manage.py" ] || { echo "missing $STAGE/manage.py" >&2; exit 1; }
"$PY" -c 'import sys; assert sys.version_info >= (3, 10), sys.version' \
    || { echo "Python >= 3.10 required (Django 5.2); use the bundled runtime" >&2; exit 1; }

[ -x "$STAGE/venv/bin/python" ] || "$PY" -m venv "$STAGE/venv"
"$STAGE/venv/bin/python" -m pip install --no-cache-dir --disable-pip-version-check -q -r "$STAGE/requirements-gateway.txt"

# Gateway settings, read by manage.py and the services from wh-project/.env.
if [ ! -f "$STAGE/.env" ]; then
    if [ -f "$TARGET/.env" ] && grep -q '^DB_ENGINE=sqlite' "$TARGET/.env"; then
        cp -p "$TARGET/.env" "$STAGE/.env"      # update: keep this gateway's settings
    else
        umask 077
        secret=$("$PY" -c 'import secrets; print(secrets.token_urlsafe(50))')
        cat > "$STAGE/.env" <<ENV
DJANGO_ENV=production
DEBUG=False
DB_ENGINE=sqlite
DB_PATH=$TARGET/db.sqlite3
SECRET_KEY=$secret
ALLOWED_HOSTS=127.0.0.1,localhost
MQTT_BROKER_HOST=127.0.0.1
MQTT_BROKER_PORT=5003
ENV
        umask 022
    fi
fi

cd "$STAGE"
venv/bin/python manage.py check --deploy --fail-level ERROR >/dev/null 2>&1 \
    || venv/bin/python manage.py check --deploy --fail-level ERROR
echo "ready in $STAGE; switch with: sudo sh $STAGE/deploy/gateway/cutover.sh"
