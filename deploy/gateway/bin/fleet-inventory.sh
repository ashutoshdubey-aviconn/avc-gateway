#!/bin/sh
# Read-only inventory of field gateways through their reverse-tunnel ports.
# Run where the tunnels end (the cloud server), as a user whose SSH keys the
# gateways accept. Changes nothing on the gateways: it only reads files.
#
#   sh fleet-inventory.sh ports.txt > inventory.csv
#
# ports.txt: one gateway per line, "<site_id> <home_gateway_id> <tunnel_port>".
# Extra ssh options (key file, user) via SSH_OPTS, e.g.
#   SSH_OPTS="-i ~/.ssh/gateways_key" sh fleet-inventory.sh ports.txt
HOST=${HOST:-localhost}
USER_=${GW_USER:-odroid}
echo "site_id,home_gateway_id,port,reachable,model,ubuntu,arch,python,code"
while read -r site hgw port; do
    [ -n "$port" ] || continue
    # shellcheck disable=SC2086
    out=$(ssh -n -o BatchMode=yes -o ConnectTimeout=10 $SSH_OPTS -p "$port" "$USER_@$HOST" '
        m=$(tr -d "\0" < /proc/device-tree/model 2>/dev/null || sed -n "s/^Hardware[^:]*: //p" /proc/cpuinfo | head -1)
        u=$(lsb_release -rs 2>/dev/null || sed -n "s/^VERSION_ID=//p" /etc/os-release | tr -d "\"")
        a=$(uname -m)
        p=$(ls /home/odroid/gateway-latest-code/wh-project/venv/bin/python3* 2>/dev/null | head -1)
        p=$([ -n "$p" ] && "$p" -V 2>&1 | cut -d" " -f2)
        d=/home/odroid/gateway-latest-code/wh-project
        if [ -f $d/VERSION ]; then c=$(sed -n "s/^version=//p" $d/VERSION)
        elif [ -f $d/deploy/gateway/cutover.sh ]; then c=optimized
        else c=legacy; fi
        printf "%s,%s,%s,%s,%s" "$m" "$u" "$a" "$p" "$c"' 2>/dev/null) \
        && echo "$site,$hgw,$port,yes,$out" \
        || echo "$site,$hgw,$port,no,,,,,"
done < "${1:?ports file}"
