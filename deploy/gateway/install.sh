#!/bin/sh
# Install a release side by side with the old code. Run as odroid, no sudo.
# Starts nothing and does not touch the running Celery services.
#
#   sh install.sh <release-name>
#
# Expects the code already copied to /home/odroid/asem/releases/<release-name>/app
set -eu

REL_NAME=${1:?usage: install.sh <release-name>}
BASE=/home/odroid/asem
REL=$BASE/releases/$REL_NAME
APP=$REL/app
PY=${PYTHON:-python3}   # N2+: system Python 3.10. XU4/C1+: bundled Python 3.12 (later)

[ -f "$APP/manage.py" ] || { echo "missing $APP/manage.py" >&2; exit 1; }
"$PY" -c 'import sys; assert sys.version_info >= (3, 10), sys.version' \
    || { echo "Python >= 3.10 required (Django 5.2); use the bundled runtime" >&2; exit 1; }

mkdir -p "$BASE/data" "$BASE/logs" "$BASE/backups"

if [ ! -f "$BASE/gateway.env" ]; then
    umask 077
    secret=$("$PY" -c 'import secrets; print(secrets.token_urlsafe(50))')
    cat > "$BASE/gateway.env" <<ENV
DJANGO_ENV=production
DEBUG=False
DB_ENGINE=sqlite
DB_PATH=$BASE/data/db.sqlite3
LOG_DIR=$BASE/logs
SECRET_KEY=$secret
ALLOWED_HOSTS=127.0.0.1,localhost
MQTT_BROKER_HOST=127.0.0.1
MQTT_BROKER_PORT=5003
ENV
    umask 022
    echo "created $BASE/gateway.env"
fi

if [ ! -x "$REL/venv/bin/python" ]; then
    "$PY" -m venv "$REL/venv"
fi
"$REL/venv/bin/pip" install --no-cache-dir --disable-pip-version-check -q -r "$APP/requirements-gateway.txt"

# Back up the database before migrating it.
if [ -f "$BASE/data/db.sqlite3" ]; then
    "$REL/venv/bin/python" - "$BASE/data/db.sqlite3" "$BASE/backups/db-before-$REL_NAME.sqlite3" <<'PYEOF'
import sqlite3, sys
src = sqlite3.connect(sys.argv[1]); dst = sqlite3.connect(sys.argv[2])
src.backup(dst); dst.close(); src.close()
PYEOF
fi

set -a; . "$BASE/gateway.env"; set +a
cd "$APP"
"$REL/venv/bin/python" manage.py migrate --noinput
"$REL/venv/bin/python" manage.py check --deploy --fail-level ERROR >/dev/null

ln -sfn "$REL" "$BASE/current.new" && mv -T "$BASE/current.new" "$BASE/current"
echo "installed $REL_NAME -> $BASE/current (services not started)"
