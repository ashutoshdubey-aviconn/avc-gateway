# Gateway changelog

What each gateway release contains. Every release is a git tag; the release
tarball carries this file, a `VERSION` file and a `CHANGES` file (the commits
since the previous release), and `deploy/gateway/bin/gateway-version` shows
them on the gateway.

## Version numbers

`vMAJOR.MINOR.PATCH`, tagged on the commit the tarball is built from.

- **MAJOR**: big change to how the gateway runs (v1 legacy, v2 Phase 1,
  v3 Phase 2 new architecture).
- **MINOR**: new feature or setting, same data layout.
- **PATCH**: bug or security fix only.

A build from a commit after a tag is named like `v2.0.0-3-gabc1234`
(3 commits after v2.0.0, commit abc1234): a test build, never for the field.

Old gateways (XU4, C1+) on the legacy code get Phase 3 patch releases
`v1.1.x`, from a branch off `v1.0-legacy`.

## [Unreleased] – planned for the Phase 1 release (ODROID-N2+)

Scope approved 9 Dec 2026. The architecture stays: Celery + RabbitMQ +
PostgreSQL, same log directories and service names. The code base (Django
5.2 release or the legacy code with patches) is still to be decided, and
with it the version number.

### Changed (planned)
- init.d services moved to systemd, same names: `celery-worker` (Celery
  workers for queue1 / queue2), `django-runserver`, `pymodbus`, and the
  reverse SSH tunnel; restarted by systemd if they stop.
- The MQTT tasks are queued on every Celery worker start; the
  `checkCeleryThreads.py` cron job (board reboot) is removed.
- RabbitMQ `consumer_timeout` off; Celery prefetch 1.
- PostgreSQL: fsync / full_page_writes on, parallel queries off, small
  memory settings, nightly `pg_dump` (7 days) and a dump before each update.
- Logs stay in `celerylogs/celery_logs_of_gateway.log` and
  `pymodbusLogs/pymodbus.log`, one line per reading, rotated daily (30 days).

### Added (planned)
- Automatic RabbitMQ reset when it fails to start (Mnesia / I/O errors):
  rename `/var/lib/rabbitmq`, fresh directory, start, restart Celery.
  Replaces `rabbitmq_health_check.sh`.
- Fixed RS485 port names by USB socket, BUS1 / BUS2 config; network and
  hardware watchdogs.

### Security (planned, approved 9 Dec)
- SSH key-only login, fail2ban, an SSH key per gateway. Root stays
  reachable from the server by key only (PermitRootLogin prohibit-password).
- One supervision script: daily file-change check of the network config,
  if-up / if-down scripts, crontabs, authorized_keys, sudoers and our code.
- Secrets out of the code: the API key in the provisioning scripts and the
  `echo <password> | sudo -S` lines (replaced by a sudoers rule).

### Added (done, not released yet)
- `gateway-usage.py`: CPU, RAM, temperature and disk writes per service,
  for before / after comparison.
  Runs as the `gateway-usage` service (`deploy/gateway/systemd/gateway-usage.service`):
  `/usr/local/bin/gateway-usage`, one CSV per 24 h in `/var/log/gateway-usage`,
  across reboots and code switches.
- `rollback.sh` / `cutover.sh`: no longer stop before writing `versions.log`
  when the code has no VERSION file.
- `gateway-version`, `CHANGELOG.md`, `VERSION` and `CHANGES` in every
  release, install history in `versions.log`.
- `provision_gateway`, `import_meter_topics`; one log line per energy reading.
- Meter jumps, spikes and resets handled in code (`wareApp/energy/reading_guard.py`), live-tested on the bench N2+ 9 Dec. No fixed kW limit: each meter is compared with its own last 12 counted steps.
  - `inf`, `nan`, negative, text and 0 readings are ignored with a log line.
  - A rise more than 10x the meter's biggest recent step is held (not counted, not sent). If the next reading is back between the old and the held value, the held reading is dropped as a spike: 500, 600, 503, 505, 506 counts 6. Further big steps keep holding.
  - A held rise confirmed by normal steps is counted: in full when the jump is about the size of the steps (load really rose; an idle meter switched on counts after one reading), or by re-basing to the first held reading when the jump is much larger than the steps (meter count moved). 10 rising readings are accepted whatever the steps, so a leg never stays stuck.
  - Lower readings are skipped (legacy ERROR still sent); 3 steadily rising lower readings (`ENERGY_REBASE_READINGS`) re-base the meter instead of leaving it on "smaller than previous".
  - The first reading's value is logged ("Reference reading set for <meter>: <value>"); payload spaces are stripped.
  - Limits: after a gateway restart a meter needs 3 counted readings before spikes are held; two rising spikes in a row on an idle meter would be counted.

### Phase 1 build (bench test 11 Dec: 44 of 45 pass, the fail was the test)
- Celery back (decision 11 Dec): `celery-worker` runs one Celery worker on
  queue1 / queue2. On start it empties both queues and queues `mqtt_client1` /
  `mqtt_client2` once; a client that stops queues itself again after 5 s.
  Prefetch 1, ack on receipt, no gossip / mingle, broker heartbeat 30 s.
- RabbitMQ (`phase1-system.sh`, called by `cutover.sh`): `consumer_timeout` off;
  a failed start is retried 3 times, then `rabbitmq-reset` runs the field
  procedure (rename `/var/lib/rabbitmq`, fresh directory, start, restart
  `celery-worker`), at most once an hour.
- PostgreSQL: `conf.d/gateway.conf` (fsync / full_page_writes / synchronous_commit
  on, parallel query off, localhost only, small memory); nightly `pg_dump` to
  `/var/backups/gateway`, 7 days kept (`gateway-pgdump.timer`).
- Celery and its packages added to `requirements-gateway.txt`.
- A client whose worker process dies is queued again (`task_failure`);
  `celery-worker` stops with a Celery cold shutdown (SIGQUIT).
- Messages to the cloud are published with QoS 1 (consumption, recovery,
  load, runtime); mosquitto persistence on and the bridge keeps unsent
  messages while the link is down (`local_cleansession false`).
- `gateway-watch` (timer, every 5 min) replaces the cron checks that rebooted
  the board: MQTT clients down -> restart `celery-worker` (3 per 6 h, then
  reboot); RabbitMQ not answering -> `rabbitmq-reset`; pymodbus silent ->
  restart pymodbus (never a reboot for a missing converter); cloud
  unreachable -> NetworkManager restart (10 min), router reboot for jrd
  hotspots (20 min), board reboot (45 min); one reboot per 6 h at most.
  Daily file-change check, RTC battery warning, disk use. The 3-hourly
  hotspot reboot (`hotspotrestart.sh`) is no longer run.
- Boot tunnel as the `autossh-tunnel` service (ports from `autossh.sh`); a
  remote "stop" now stops only the remote-access tunnel.
- Remote "restart" reboots the gateway again (as legacy), through a sudoers
  rule; no sudo passwords in the code or the legacy scripts.
- SSH: key-only when odroid has a key, root by key only, no X11; fail2ban for
  the LAN side (tunnel logins come from 127.0.0.1 and are not banned).
- No default `SECRET_KEY`; the cloud API token in the provisioning scripts
  comes from `PROVISION_SECRET_TOKEN` (environment or `.env`). It is still in
  the git history: change it on the server.
- Meter script in git (`deploy/gateway/meter`): `UsbPort` = AUTO / BUS1 /
  BUS2 / device; fixed names `/dev/rs485-busN` by USB socket
  (`gateway-rs485 learn`); topic prefix in `meter.conf`.
- Hardware watchdog (30 s), journal capped at 100 MB, logrotate for `logs/`
  (multi-process safe `WatchedFileHandler`).
- Django 5.2.20, djangorestframework 3.18.2, urllib3 2.8.0, sqlparse 0.6.0,
  certifi 2026.10.18 (pip-audit clean); the release build runs pip-audit.
- `push-update.sh`: send a release over SSH / the tunnel, install, switch.
- After the bench test: logrotate needs `su root syslog` for `/var/log`;
  Celery no longer replaces the app logging (`logs/system.log` written again).
  Not yet on the bench (next cutover).

### Not in this release
- Firewall: later (gateways sometimes go online over Wi-Fi modules).
- Cloud server changes (tunnel account, bridge TLS): none in Phase 1.
- Health topic: on hold until the server's new code is live.
- Removing Celery, RabbitMQ or PostgreSQL: Phase 2. (A no-Celery,
  SQLite design ran on the bench N2+ from 4 Dec as a trial.)

## v1.0-legacy – 2 Jul 2026

The code running on the field gateways before modernization: Django 2.2.2,
Celery 4.4.1 with RabbitMQ, PostgreSQL, paho-mqtt 1.5.1, the board's own
Python (3.5 – 3.10).
