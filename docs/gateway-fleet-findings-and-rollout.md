# Gateway fleet: N2+ scan findings and per-model rollout plan

Companion to [gateway-modernization-plan.md](gateway-modernization-plan.md).
That document covers the target architecture. This one covers what is really
on a gateway today (scan of the bench ODROID-N2+ at 192.168.1.100 on
2026-12-03, read-only, without sudo) and how to move the three models, on
their different Ubuntu versions, to the new code.

## 1. What the N2+ is running today

| Item | Found |
|---|---|
| Board / OS | ODROID-N2Plus, Ubuntu 22.04.5 minimal, Hardkernel kernel 4.9.337, glibc 2.35 |
| RAM | 1862 MB, ~435 MB used, no swap |
| Storage | 14 GB root on mmcblk0, 36% used |
| Python | system 3.10.12; app venv 3.10.12; pymodbus venv 3.10.12 |
| App code | **Not a git checkout.** Old layout `wh-project/warehouse/wareApp`, Django 2.2.2, Celery 4.4.1, paho-mqtt 1.5.1, PostgreSQL 14 |
| `tasks.py` | 985 lines. Matches `main` except: autossh target host, and **recovery messages are batched** (see 3.1) |
| Broker | mosquitto 2.0.11, port 5003 on 0.0.0.0, `allow_anonymous true`, `user root`, **`persistence false`**, bridge to `asem.aviconncorp.com:1883` (plain MQTT, no TLS), `topic # both 2`, `cleansession true` |
| Other daemons | RabbitMQ 3.9 (0.0.0.0:5672/15672/25672/4369), PostgreSQL 14 (localhost), NetworkManager, ModemManager |
| Local MQTT clients | Only the two Celery MQTT clients and the cloud bridge. No LAN device talks to port 5003 |
| Meter reader | `pymodbus/openhab_script.py`: Modbus RTU over USB serial, config from `newopenhab.csv` (poll 30 s), publishes to `/asem/aviconn/$siteId/$hgwId/out/<topic>/localstate`. Crashing here with "No Modbus port found" (no meter on the bench) |
| Services | LSB init.d scripts: `celery-worker`, `django-runserver`, `pymodbus`. systemd: `autowifi.service` (oneshot, nmcli), `odroid-tweaks` |
| HTTP API | `django-runserver` is "active (exited)" but **nothing listens on 8005**, so the HTTP recovery fallback is not reachable |
| Cron | `@reboot autossh.sh`; every 30 min `findDoubleUSBPorts.py` (**file is `_bck`, job fails**); hourly `checkCeleryThreads.py` (reboots if workers ≠ 2); weekly reboot Fri 10:00; every 3 h reboot the 4G router via its web API |
| Watchdog scripts | `gateway-restart.py` (reboot after 25 failed pings), `pymodbus_service_check.py` (reboot if no log line in 1 h), `rabbitmq_health_check.sh` (wipes Mnesia), all with a **hard-coded sudo password** |
| Clock | RTC `rtc-pcf8563` present and correct now, NTP synced. But this boot's services started stamped **2026-06-20**, five months behind, until NTP fixed it. The RTC is not used at boot, or its battery is missing |
| Hardware watchdog | `/dev/watchdog` present, not used |
| Thermal | SoC 29 °C, DDR 32 °C (idle) |
| Memory hogs | RabbitMQ ~95 MB, 4 Celery processes ~215 MB, PostgreSQL ~70 MB, mosquitto ~8 MB |
| Logs | Celery logs show `PreconditionFailed 406 ... acknowledgement timed out (1800000 ms)`: RabbitMQ kills the never-ending MQTT tasks every 30 min. Also `ValueError: invalid literal for int(): '$siteId'` |
| Provisioning | Interactive `ProvisioningScriptSaving.py` / `ProvisioningScriptWHTM.py` create Customer/Site/Aisle/Meter rows, then write `$siteId`/`$hgwId` into the mosquitto config. On this unit the placeholders are still literal, so the device is **not provisioned** (cause of the `'$siteId'` error) |

Same layout on every gateway (per you), so the scan is the template for the
fleet. The inventory script (`scripts/gateway_inventory.sh`) now also reports
these service names and the provisioning placeholders. Run it on one XU4 and
one C1+ before Phase 3.

## 2. Problems ranked by risk

1. **Daily recovery topic and recovery batching differ between the branch and the field (data reaches the cloud wrong).** See 3.1. This must be fixed before any rollout.
2. **mosquitto `persistence false`.** QoS 2 messages queued for the bridge while the uplink is down are lost on a broker restart or reboot. Together with the scheduled reboots (weekly, router every 3 h, watchdog scripts) this is the largest data-loss window in the field.
3. **Clock at boot.** Readings written before NTP sync get the wrong hour or date. On a site without internet the clock never corrects.
4. **Reboot as the only remedy.** Five separate scripts reboot the board. Each reboot drops in-memory MQTT queues (see 2) and adds a window before NTP sync (see 3).
5. **Security.** Anonymous broker on 0.0.0.0 running as root; RabbitMQ (with management UI) on 0.0.0.0; cloud bridge over plain MQTT; sudo password in clear text in 6+ scripts (rotate it on every gateway after rollout); `ALLOWED_HOSTS=['*']`, runserver on 0.0.0.0.
6. **Celery/RabbitMQ is the wrong tool here.** Long-running MQTT loops as Celery tasks cause the 406 ack timeout, restarts every 30 min, ~310 MB RAM, and the `checkCeleryThreads` reboot loop.
7. **Provisioning by hand** (interactive prompts plus text substitution into config files). It cannot be repeated or checked, and it conflicts with migration 0004's seeded `office` site.
8. Broken cron job, unrotated pid files, and no version stamp on the device: you cannot tell which code a gateway runs.

## 3. Code fixes needed in this branch before rollout

### 3.1 Recovery message parity (found in this scan)

The gateways in the field (and `main`) publish daily recovery on
`.../in/recovery/dailyConsumption//state`, with **two slashes** because
`"dailyConsumption/" + "/state"`. MQTT treats the empty level as part of the
topic. The branch sends `.../dailyConsumption/state`. Unless the cloud
subscribes with a wildcard, upgraded gateways' daily recovery would not
reach it.

Batching also differs:

| | Daily | Hourly |
|---|---|---|
| Field gateway | **one** message per aisle group: all dates comma-joined | **one** message: all hours comma-joined, then 2 s sleep |
| `main` | one message per date, but the date never advances: **infinite loop** | one message per hour, 2 s sleep each |
| Branch | one message per date | one message per hour, 2 s sleep each |

The field format is the one the cloud already parses, and it is far cheaper:
a 3-day outage is 2 messages instead of 75 messages plus 2.5 minutes of
sleeps. Recommendation: send the field format exactly (batched payloads,
double-slash daily topic) and add a parity test with a sample payload
captured from the field.

### 3.2 Others already listed in the main plan

- Migration 0004 seeds site 164 "office" into every DB.
- `integration.py` has a password default.
- Rename `apparent_enery.py`.
- Remove the empty `wareApp/tasks/`.

## 4. Handling different Ubuntu and Python versions

### 4.1 The rule

**The app never uses the OS Python, OS pip, or OS database.** Each release
ships its own interpreter and wheels. From the OS it needs only the kernel,
glibc ≥ 2.17, systemd, sh, tar, and openssl for signature checks. Those are
present on 16.04, 18.04, 20.04 and 22.04.

| Model | Arch | OS in field | glibc | systemd | mosquitto in OS | OS Python | Runtime we ship |
|---|---|---|---|---|---|---|---|
| N2+ | aarch64 | 22.04 | 2.35 | 249 | 2.0.11 | 3.10 | Python 3.12 `aarch64-unknown-linux-gnu` |
| XU4 | armv7 (armhf) | 20.04 | 2.31 | 245 | 1.6.9 | 3.8 | Python 3.12 `armv7-unknown-linux-gnueabihf` |
| XU4 | armv7 (armhf) | 16.04 | 2.23 | 229 | 1.4.8 | 3.5 | same armv7 bundle |
| C1+ | armv7 (armhf) | 18.04 | 2.27 | 237 | 1.4.15 | 3.6 | same armv7 bundle |

So there are two runtime bundles (aarch64, armv7) built from one codebase.
Every model ends up with the same Python 3.12, Django and paho versions, so
there is a single code path to test, plus one test pass per OS image.

Wheels: build the armv7 and aarch64 wheels once (only pure-Python packages
are needed once PostgreSQL is gone; `psycopg2` and `tenacity` are dropped)
and ship them inside the bundle. Gateways never run `pip` against PyPI.

### 4.2 Version-specific traps and how the plan avoids them

| Trap | Affects | Handling |
|---|---|---|
| systemd < 239 has no `systemd-time-wait-sync` | 16.04, 18.04 | Our own `ExecStartPre=wh-project/deploy/gateway/bin/wait-for-clock` (waits up to 2 min for NTP, then starts anyway with a warning instead of blocking forever) |
| systemd 229 lacks newer directives (`StartLimitIntervalSec` under `[Unit]`, sandboxing options) | 16.04 | Unit templates use only directives available in 229. Test-load each unit with `systemd-analyze verify` on a 16.04 image |
| mosquitto 1.4 vs 2.0 config differences (2.0 needs an explicit listener; `allow_anonymous` defaults change) | all | Render `asem.conf` from a template per broker version; always use `listener 5003 127.0.0.1` |
| OpenSSL 1.0.2 cannot verify Ed25519 | 16.04 | Sign releases with ECDSA P-256 and verify with `openssl dgst -sha256 -verify` (works on 1.0.2 through 3.0) |
| Old CA bundle on 16.04 (Let's Encrypt chain change in 2021) | 16.04 | Updater calls `curl --cacert` with a CA file shipped in the release, a CA file we ship and control |
| Ansible ≥ 2.17 needs target Python ≥ 3.7; 16.04 has 3.5 | 16.04, 18.04 | Install and update are a plain POSIX sh script plus tar. Ansible is optional, not required |
| pymodbus 2.5.2 on Python 3.12 is untested | all | Phase 2 keeps the meter reader on its current venv, managed only by a new systemd unit. Move it to the bundled Python after a bench test with a real meter |
| Kernel 4.9 (N2+) and 3.10/4.14 (C1+/XU4) | all | Nothing in the stack needs newer kernel features. Avoid io_uring and similar in dependencies |

### 4.3 Should old boards upgrade Ubuntu instead?

Not as part of this rollout. A remote `do-release-upgrade` on a gateway
without console access fails often and bricks the device, and the Hardkernel
kernels for C1+/XU4 are pinned to old releases. The bundled runtime removes
the need. Re-image an XU4 to 20.04 when someone is on site anyway. C1+
(discontinued, 1 GB) stays on 18.04 until replaced.

## 5. Target layout on every gateway

The code stays at the path every gateway already uses, so people, scripts
and habits keep working. `wh-project` becomes a link to the active release.

```
/home/odroid/gateway-latest-code/
  wh-project -> releases/2026.12.03-…   # same path as today: manage.py, venv/, .env
  releases/<version>/                   # one folder per release (code + its own venv)
  releases/legacy-wh-project/           # the old Celery code, kept for rollback
  data/db.sqlite3                       # WAL, synchronous=FULL; kept across releases
  data/backups/                         # copy taken before every migration
  gateway.env                           # this gateway's settings (also wh-project/.env)
  logs/                                 # app logs (mqtt, recovery, system)
  celerylogs/, pymodbusLogs/, *.sh      # unchanged
/var/lib/mosquitto/                     # persistence ON (separate step)
```

On the XU4 and C1+, each release folder also carries the bundled Python 3.12
(`releases/<version>/python/`) and its venv is built from that.

| Old path / mechanism | New |
|---|---|
| `wh-project/warehouse/wareApp`, `warehouse/settings.py` | same `wh-project` path (link to the release): `wareApp/`, `warehouse/settings/production.py` + `gateway.env` |
| `venv/` built with system Python | `wh-project/venv` (system Python 3.10 on N2+, bundled 3.12 on XU4/C1+) |
| PostgreSQL `warehouse` DB | `gateway-latest-code/data/db.sqlite3` (one-time migration, Postgres data kept for rollback) |
| `celery-worker` init.d + RabbitMQ | `celery-worker.service` (same name, native systemd unit): both MQTT clients, `manage.py run_mqtt --role all`, no Celery |
| `django-runserver` on 0:8005 | `django-runserver.service` (same name): gunicorn on 127.0.0.1:8005 |
| `pymodbus` init.d | `pymodbus.service` (same name, same script/venv/log), restarted when it stops |
| `@reboot autossh.sh` | `asem-tunnel.service` (autossh, `Restart=always`, key auth only) |
| `checkCeleryThreads`, `pymodbus_service_check`, `gateway-restart`, `rabbitmq_health_check` | `asem-health.timer` with an escalation ladder (6.2) |
| Weekly reboot, 3-hourly router reboot | Removed, or made conditional (decision for you, 8) |
| Interactive provisioning + `$siteId`/`$hgwId` substitution | `manage.py provision --site … --hgw …` writes DB rows + `gateway.env`; mosquitto and meter configs are rendered from it |
| Hard-coded sudo passwords | Gone. Services run as `asem` user; the few privileged actions go through a small sudoers rule for exact commands |

## 6. Runtime design on the device

### 6.1 Units

Service names stay the same as on today's gateways, so operators and existing habits keep working. A native unit in `/etc/systemd/system` takes precedence over the `/etc/init.d` script of the same name; the scripts stay on disk for rollback.

- `celery-worker.service`: both MQTT clients in one process (`run_mqtt --role all`; if either client stops, the process exits and systemd restarts it). `ExecStartPre=wait-for-clock`, `Restart=always`, `RestartSec=5`. Later: `WatchdogSec=120` with `WATCHDOG=1` from the MQTT loop.
- `pymodbus.service`: `Restart=always`, `RestartSec=30`.
- `django-runserver.service`: gunicorn on 127.0.0.1:8005.
- Later: `asem-tunnel.service`, `asem-update.timer` (daily with random delay), `asem-backup.timer` (nightly).
- systemd `RuntimeWatchdogSec=60` in `system.conf` to use `/dev/watchdog`: a hung kernel reboots by itself, so cron reboot scripts are unnecessary.

### 6.2 Health ladder (replaces the five reboot scripts)

1. Unit not alive or watchdog missed → systemd restarts that unit.
2. No meter publish for 10 min → restart `pymodbus`; log the USB device list (replaces the broken `findDoubleUSBPorts` job).
3. No internet for 15 min → restart NetworkManager/ModemManager; then power-cycle the router through its API.
4. Still failing after 2 h → reboot, at most once every 6 h, recorded in a state file.

Reboots become rare, so mosquitto with persistence keeps queued data across them.

### 6.3 Broker

```
listener 5003 127.0.0.1
allow_anonymous true          # localhost only
persistence true
persistence_location /var/lib/mosquitto/
autosave_interval 60
max_queued_messages 100000
connection <hgwId>
address asem.aviconncorp.com:8883   # TLS, once the cloud listener exists
cleansession false
topic # both 2 /Acclivate/iOmniControl/<siteId>/<hgwId>/ /Acclivate/iOmniControl/<siteId>/<hgwId>/
```

`cleansession false` plus persistence means the cloud side keeps QoS 1/2
messages for the gateway while the link is down, and the gateway keeps its
outbound queue on disk. The TLS bridge needs a cloud-side 8883 listener. Do
it as a separate step, since every gateway changes at once.

## 7. One-time migration of an existing gateway

Run by `asem-install.sh` over the existing reverse SSH tunnel. Needs sudo
once, entered by the operator or through a one-time key, never stored.

1. **Preflight (no changes):** model, arch, OS, free disk ≥ 300 MB, RTC, clock synced, Postgres reachable, row counts per table, provisioned (`$siteId` not literal). Abort on any failure.
2. **Install side by side:** unpack the release into `gateway-latest-code/releases/<ver>` and run `deploy/gateway/install.sh` (no sudo). Old services keep running.
3. **Data copy:** `manage.py export_legacy` reads Postgres (old schema) → writes SQLite (new schema) → compares row counts and sums of `unit_consumption` / `cumulative_consumption` per aisle group. Abort and clean up on any mismatch.
4. **Cutover (< 1 min):** stop `celery-worker`, `django-runserver`; run the delta copy for rows written since step 3; start the native `celery-worker`, `django-runserver` and `pymodbus` units (`deploy/gateway/cutover.sh`). Energy is computed from cumulative meter readings (`Leg_Meter_Reading`), so meter samples missed during the cutover lose no kWh. The next reading carries the full delta. (Verify this on the bench with a real meter.)
5. **Verify for 15 min:** messages flowing, consumption increasing, no errors. Otherwise **rollback**: stop new units, start old init.d services. Postgres was never modified.
6. **Clean up (after 30 days stable):** disable and remove RabbitMQ, Celery, PostgreSQL, the old cron entries and scripts; rotate the sudo password.

## 8. Rollout order

| Wave | Devices | Gate to continue |
|---|---|---|
| 0 | Bench N2+ (192.168.1.100) + a bench XU4 and C1+ if available; simulated meter | All tests, 72 h soak, reboot and power-cut tests, pull network for 6 h → zero loss |
| 1 | 1 live N2+ | 7 days, cloud data matches the gateway DB |
| 2 | 1 XU4 on 20.04, 1 XU4 on 16.04, 1 C1+ | 7 days each |
| 3 | 10% of fleet, mixed models | 7 days |
| 4 | Rest, in batches of ~20 | Stop on any regression |

Updates after migration go through the pull updater (canary → pilot →
stable channels) described in the main plan.

## 9. Decisions for you

1. **Recovery format (3.1):** keep the field format exactly (my recommendation), or confirm with the cloud team that it accepts per-date messages on the single-slash topic.
2. **Scheduled reboots:** drop the weekly Friday reboot and make the 3-hour router reboot conditional on lost connectivity?
3. **HTTP recovery fallback:** it is not running on this device today. Keep it (localhost API) or drop it and rely on MQTT recovery only?
4. **Bridge TLS:** can the cloud broker open 8883 with per-gateway credentials?
5. **Access to the fleet:** is every gateway reachable through the asem server's reverse tunnels, and is there a list of gateway → tunnel port → model?
6. **Bench hardware:** is there a spare XU4 and C1+ with a Modbus meter for wave 0?
