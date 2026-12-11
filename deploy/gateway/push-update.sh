#!/bin/sh
# Send a release to a gateway over SSH (e.g. the reverse tunnel from the
# server) and prepare it; run on the laptop or the server, not on a gateway.
#
#   [PORT=<ssh port>] sh deploy/gateway/push-update.sh [-y] <tarball> <user@host>
#   PORT=20118 sh deploy/gateway/push-update.sh dist/gateway-v2.0.0-aarch64.tar.gz odroid@localhost
#
# Checks the .sha256 next to the tarball, copies both, checks them again on
# the gateway, unpacks into /home/odroid/wh-project.new and runs install.sh
# (as odroid, nothing is switched). Then asks for the sudo password once to
# run cutover.sh (-y: do not ask before switching). Rollback on the gateway:
#   sudo sh /home/odroid/gateway-latest-code/wh-project/deploy/gateway/rollback.sh
set -eu
YES=0; [ "${1:-}" = -y ] && { YES=1; shift; }
[ $# -eq 2 ] || { sed -n '2,13p' "$0" >&2; exit 2; }
TGZ=$1; DEST=$2; PORT=${PORT:-22}
[ -f "$TGZ" ] && [ -f "$TGZ.sha256" ] || { echo "need $TGZ and $TGZ.sha256" >&2; exit 1; }
(cd "$(dirname "$TGZ")" && sha256sum -c --quiet "$(basename "$TGZ").sha256") || { echo "checksum mismatch" >&2; exit 1; }
NAME=$(basename "$TGZ")

scp -q -P "$PORT" "$TGZ" "$TGZ.sha256" "$DEST:/home/odroid/"
ssh -p "$PORT" "$DEST" sh -s "$NAME" <<'REMOTE'
set -eu
cd /home/odroid
sha256sum -c --quiet "$1.sha256" || { echo "checksum mismatch on the gateway" >&2; exit 1; }
[ ! -e wh-project.old ] || { echo "/home/odroid/wh-project.old exists (kept for rollback); remove it first" >&2; exit 1; }
rm -rf wh-project.new && mkdir wh-project.new
tar -xzf "$1" -C wh-project.new
sh wh-project.new/deploy/gateway/install.sh
rm -f "$1" "$1.sha256"
REMOTE
if [ "$YES" = 0 ]; then
    printf 'Switch the gateway to it now (cutover.sh)? [y/N] '; read -r a; [ "$a" = y ] || { echo "not switched; it waits in /home/odroid/wh-project.new"; exit 0; }
fi
ssh -t -p "$PORT" "$DEST" sudo sh /home/odroid/wh-project.new/deploy/gateway/cutover.sh
