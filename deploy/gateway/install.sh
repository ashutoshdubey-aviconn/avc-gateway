#!/bin/sh
# Prepare the optimized code in /home/odroid/wh-project.new. Run as odroid,
# no sudo. Starts nothing; cutover.sh then replaces
# /home/odroid/gateway-latest-code/wh-project with it.
#
# From a release tarball (build-release.sh; aarch64 = N2+, armv7 = XU4/C1+):
#   mkdir /home/odroid/wh-project.new
#   tar -xzf gateway-<version>-<arch>.tar.gz -C /home/odroid/wh-project.new
#   sh /home/odroid/wh-project.new/deploy/gateway/install.sh
# The tarball brings its own Python and packages; nothing is downloaded.
#
# wh-project afterwards holds only: manage.py, warehouse/, wareApp/, venv/,
# .env (this gateway's settings), db.sqlite3, logs/, the provisioning
# scripts and deploy/gateway (service files and these scripts).
set -eu

STAGE=$(cd "$(dirname "$0")/../.." && pwd)
TARGET=/home/odroid/gateway-latest-code/wh-project
[ -f "$STAGE/manage.py" ] || { echo "missing $STAGE/manage.py" >&2; exit 1; }

if [ -f "$STAGE/VERSION" ]; then
    # Release tarball: Python and packages are already in venv/.
    arch=$(sed -n 's/^arch=//p' "$STAGE/VERSION")
    case "$(uname -m)" in
        aarch64|arm64) want=aarch64 ;;
        armv7l|armv7*|armhf) want=armv7 ;;
        *) want=$(uname -m) ;;
    esac
    [ "$arch" = "$want" ] || { echo "this is the $arch build; this board needs $want" >&2; exit 1; }
    PY=$STAGE/venv/bin/python
    "$PY" -c 'import django, paho.mqtt' || { echo "bundled runtime does not start" >&2; exit 1; }
else
    # Plain source copy: build venv/ from the OS Python (N2+ only; 3.10+).
    PY=${PYTHON:-python3}
    "$PY" -c 'import sys; assert sys.version_info >= (3, 10), sys.version' \
        || { echo "Python >= 3.10 required (Django 5.2); use a release tarball" >&2; exit 1; }
    [ -x "$STAGE/venv/bin/python" ] || "$PY" -m venv "$STAGE/venv"
    "$STAGE/venv/bin/python" -m pip install --no-cache-dir --disable-pip-version-check -q -r "$STAGE/requirements-gateway.txt"
fi

# Gateway settings, read by manage.py and the services from wh-project/.env.
# Phase 1 keeps PostgreSQL: an update from the legacy code reuses the legacy
# database (name, user, password from its settings.py); the new code's
# migrations then upgrade the schema in place (cutover.sh).
if [ ! -f "$STAGE/.env" ]; then
    umask 077
    if [ -f "$TARGET/.env" ] && grep -q '^DB_ENGINE=' "$TARGET/.env"; then
        cp -p "$TARGET/.env" "$STAGE/.env"      # update: keep this gateway's settings
    else
        secret=$("$PY" -c 'import secrets; print(secrets.token_urlsafe(50))')
        if [ -f "$TARGET/warehouse/settings.py" ]; then
            # Legacy code: read its DATABASES without importing it (needs no Django 2.2).
            db=$("$PY" - "$TARGET/warehouse/settings.py" <<'PYEOF'
import ast, sys
tree = ast.parse(open(sys.argv[1]).read())
for node in tree.body:
    if isinstance(node, ast.Assign) and any(getattr(t, "id", "") == "DATABASES" for t in node.targets):
        d = ast.literal_eval(node.value)["default"]
        assert "postgresql" in d["ENGINE"], d["ENGINE"]
        for k in ("NAME", "USER", "PASSWORD", "HOST", "PORT"):
            print("DB_%s=%s" % (k, d.get(k, "")))
        break
else:
    sys.exit("no DATABASES in legacy settings")
PYEOF
)
            db="DB_ENGINE=postgresql
$db"
        else
            db="DB_ENGINE=sqlite
DB_PATH=$TARGET/db.sqlite3"
        fi
        cat > "$STAGE/.env" <<ENV
DJANGO_ENV=production
DEBUG=False
$db
SECRET_KEY=$secret
ALLOWED_HOSTS=127.0.0.1,localhost
MQTT_BROKER_HOST=127.0.0.1
MQTT_BROKER_PORT=5003
ENV
    fi
    umask 022
fi

cd "$STAGE"
venv/bin/python manage.py check --deploy --fail-level ERROR >/dev/null 2>&1 \
    || venv/bin/python manage.py check --deploy --fail-level ERROR
[ ! -f VERSION ] || echo "version: $(sed -n 's/^version=//p' VERSION)"
echo "ready in $STAGE; switch with: sudo sh $STAGE/deploy/gateway/cutover.sh"
