# Gateway modernization and fleet rollout plan

Covers the three gateway models in the field: **ODROID-N2+**, **ODROID-XU4** and **ODROID-C1+**.
Goal: one lighter codebase that runs on all three, with no data loss, and a safe way to upload it to every gateway.

Status: proposal. Memory numbers marked *estimate* must be confirmed with the inventory script in Phase 0.

Field scan of a real N2+ and the per-OS-version rollout details: [gateway-fleet-findings-and-rollout.md](gateway-fleet-findings-and-rollout.md).

---

## 1. Short answer

**Yes, the N2+ can run this software.** CPU is not the problem. Memory is: the current stack is
Django `runserver` + Celery (one worker process per core = 6 on N2+) + RabbitMQ (Erlang VM) + PostgreSQL + MQTT broker,
all inside 2 GB on flash storage.

**The C1+ (1 GB, Ubuntu 16.04/18.04) cannot run the current branch at all**, and neither can stock
Ubuntu 16.04/18.04 on the XU4:

| Requirement of current branch | Ubuntu 16.04 | Ubuntu 18.04 | Ubuntu 22.04 |
|---|---|---|---|
| Django 5.2 needs Python ≥ 3.10 | Python 3.5 ❌ | Python 3.6 ❌ | Python 3.10 ✅ |
| Django 5.2 needs PostgreSQL ≥ 14 | PostgreSQL 9.5 ❌ | PostgreSQL 10 ❌ | PostgreSQL 14 ✅ |

The fix is **not** a different framework. Remove the heavy parts, ship our own Python runtime, and use SQLite.
Keep Django: the team knows it, the tests run on it, and the code is already database-portable.

## 2. Fleet hardware

| | ODROID-N2+ | ODROID-XU4 | ODROID-C1+ |
|---|---|---|---|
| SoC | Amlogic S922X | Samsung Exynos 5422 | Amlogic S805 |
| CPU | 4× Cortex-A73 2.2 GHz + 2× A53 2.0 GHz | 4× Cortex-A15 2.0 GHz + 4× A7 1.4 GHz | 4× Cortex-A5 1.5 GHz |
| Architecture | **aarch64** (64-bit) | **armv7 / armhf** (32-bit) | **armv7 / armhf** (32-bit) |
| RAM | 2 GB DDR4 | 2 GB LPDDR3 | **1 GB** DDR3 |
| Storage | eMMC / microSD | eMMC 5.0 / microSD | eMMC 4.5 / microSD |
| RTC | Yes, battery holder on board | RTC circuit, battery optional | RTC circuit, battery optional |
| OS in field | Ubuntu 22.04 | Ubuntu 18.04 / 16.04 | Ubuntu 18.04 / 16.04 (kernel 3.10) |
| Vendor status | Current | Old, still sold | **Discontinued** (S805 no longer supplied) |
| glibc | 2.35 | 2.27 / 2.23 | 2.27 / 2.23 |

The lowest glibc is 2.23. The portable Python builds we will ship need glibc ≥ 2.17, so **one runtime works on every model and OS version**.

## 3. Target architecture on every gateway

```
 meters ──► pymodbus/openHAB ──► local MQTT broker :5003 ──► bridge to cloud (persistent, QoS 1)
                                        │
                  ┌─────────────────────┼──────────────────────┐
                  ▼                     ▼                      ▼
        gateway-data.service   gateway-control.service   gateway-monitor.timer
        (client 1: energy,     (client 2: recovery,      (temperature, disk,
         load, source...)       remote access)            heartbeat)
                  └──────────────┬──────┘
                                 ▼
                   SQLite (WAL) on eMMC  ── nightly backup
```

Changes from today:

| Today | Target | Why |
|---|---|---|
| Celery + RabbitMQ only used to keep two MQTT loops alive | 2 systemd services running `manage.py run_mqtt --role data/control` | Removes the Erlang VM and 6 worker processes. systemd restarts on crash. |
| Celery beat for temperature check (only defined in dev settings, never ran) | systemd timer every 5 min | No scheduler process |
| PostgreSQL server | SQLite in WAL mode, bundled with our Python | No server process. Same engine/version on all 3 models. Django 5.2 compatible everywhere. |
| `runserver 0:8005` on all interfaces | Gateway calls the recovery code **in-process**. HTTP API off by default. If needed: gunicorn, 1 worker, 127.0.0.1 only. | The only caller of `/api/sync/recovery/data/` is the gateway itself |
| System Python + venv per OS | Our own Python 3.12 runtime per architecture in `/opt/gateway` | Same interpreter on 16.04, 18.04, 22.04 |

### Memory budget (*estimate*, confirm in Phase 0)

| Component | Today (N2+) | Target (64-bit) | Target (32-bit XU4/C1+) |
|---|---|---|---|
| Django processes | runserver + 6 Celery workers ≈ 600–800 MB | 2 services ≈ 120–150 MB | ≈ 80–110 MB |
| RabbitMQ | ≈ 100–150 MB | 0 | 0 |
| PostgreSQL | ≈ 80–200 MB | 0 (SQLite in-process) | 0 |
| Broker (mosquitto) | ≈ 5–10 MB | same | same |
| **Total app stack** | **≈ 0.8–1.2 GB** | **≈ 150 MB** | **≈ 100 MB** |

That leaves room on the 1 GB C1+ even with openHAB/pymodbus running next to it.

### Why not something even lighter?

- **Rewrite in Go/Rust (single static binary, ~10–20 MB RAM):** lightest option and runs on any kernel, but it is a full rewrite of logic we just stabilized. Revisit only if Phase 2 measurements show Python is too heavy on the C1+.
- **Docker:** extra daemon and memory. Kernel 3.10 on the C1+ is a poor fit.
- **Reflashing all gateways to a new OS first:** needs site visits and risks bricking remote units. The bundle approach makes OS upgrades optional.

## 4. No data loss: where data can be lost today and the fix

| Risk | Today | Fix |
|---|---|---|
| App down / restarting | Meter messages are QoS 0 and dropped | Energy and runtime values are **cumulative counters**, so the next reading recovers the delta. systemd `Restart=always` keeps downtime to seconds. Hardware watchdog reboots a hung board. |
| Internet down | Gateway→cloud publishes are QoS 0 and lost; cloud must ask for recovery | Configure the broker bridge with `cleansession false`, `persistence true`, QoS 1, `queue_qos0_messages true`, large `max_queued_messages`. Messages wait **on disk** until the link returns. Server-driven recovery stays as a second safety net. |
| Power cut mid-write | PostgreSQL safe; SD cards can corrupt | SQLite WAL + `synchronous=FULL`: a committed reading survives power loss. Use eMMC, not microSD. Recommend a small UPS or supercap at sites with bad power. |
| Wrong clock after power cut | Readings stamped with a bad date are stored in the wrong hour or day | Fit RTC backup batteries (all 3 models support one). The app refuses to process readings until the clock is valid (year ≥ 2025 and NTP synced or RTC valid). Do this in the app, because `systemd-time-wait-sync` does not exist on 16.04/18.04. |
| Counter jump after long outage | Whole delta lands in the current hour | Keep legacy behaviour (cloud expects it), but log and flag deltas spanning > 1 h. Splitting across hours is optional and needs cloud team agreement. |
| Upgrade goes wrong | n/a | Back up the DB before migration. Switch versions atomically. Roll back automatically if the health check fails (section 7). |
| Flash wear-out | Logs + PostgreSQL WAL write constantly | journald size cap, app logs at WARNING to disk, `noatime`, SQLite instead of PostgreSQL. Weekly SMART/eMMC life check where supported. |

## 5. Database optimization

SQLite settings applied on every connection (Django 5.2 `OPTIONS`):

```python
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": "/var/lib/gateway/gateway.sqlite3",
        "OPTIONS": {
            "transaction_mode": "IMMEDIATE",   # no "database is locked" surprises between the 2 services
            "timeout": 10,
            "init_command": (
                "PRAGMA journal_mode=WAL;"
                "PRAGMA synchronous=FULL;"       # durability over speed: required for no-data-loss
                "PRAGMA foreign_keys=ON;"
                "PRAGMA temp_store=MEMORY;"
                "PRAGMA cache_size=-8000;"       # 8 MB page cache, fine on 1 GB
            ),
        },
    }
}
```

Query and schema work:

1. **Indexes for the per-message path.** Every energy message filters `MeterReadings` by `reading_of` and `SmartEnergyDevices` by `topic`. Neither is indexed. Add:
   `MeterReadings(reading_of, reading_for)`, `SmartEnergyDevices(topic)`, `SiteLoadPower(Associated_Site, Meter_Number)`, `SupplyLoadTimeShare(power_source, reading_from)`.
2. **Cache static mappings in memory** (device topic → leg id → aisle group, meter sources). They change only at provisioning time. Invalidate on a provisioning signal or every 10 minutes. Cuts ~10 queries per energy message to ~4.
3. **One transaction per message**, already done for energy. Extend to source/runtime handlers.
4. **Retention job** (daily timer): keep `DailySiteReading` forever; `HourlySiteReading` for an agreed period (e.g. 400 days); `RecoveryAttempt` 90 days. Then `PRAGMA optimize`.
5. **Backups:** nightly online backup with Python's `sqlite3.Connection.backup()` to `/var/lib/gateway/backups/`, keep 7. Weekly `PRAGMA integrity_check`, result reported in the heartbeat.

## 6. Other gateway-side improvements

- **Heartbeat** every 5 min on `/Acclivate/iOmniControl/<site>/<gw>/in/health/state`: app version, model, uptime, temperature, free RAM, free disk, DB size, last reading time, integrity check result. This is how the fleet rollout is monitored.
- **Hardware watchdog:** `RuntimeWatchdogSec=30` in systemd plus `WatchdogSec` on the two services (sd_notify from the MQTT loop).
- **Thermal:** alert below the throttling trip point, read from `/sys/class/thermal/thermal_zone0/trip_point_*_temp` per model instead of a fixed 85 °C. The XU4 runs hot and needs its fan working.
- **Security:** no inbound ports (HTTP API bound to 127.0.0.1 or off), secrets in `/etc/gateway/gateway.env` (mode 600), remote reboot via a narrow sudoers rule instead of a hard-coded password.
- **Logging:** stdout → journald with `SystemMaxUse=50M`; no per-process rotating files fighting each other.

## 7. Packaging and upload to every gateway

### One codebase, two runtime bundles

All runtime dependencies are pure Python (Django, DRF, django-mptt, django-extensions, django-cors-headers,
paho-mqtt, requests, python-decouple, prettytable). Celery is only imported for its logger and is removed.
psycopg2 is not needed with SQLite. So:

```
gateway-<version>-aarch64.tar.gz   → N2+
gateway-<version>-armv7.tar.gz     → XU4, C1+
  ├── python/        CPython 3.12 from python-build-standalone (per arch, needs glibc ≥ 2.17)
  ├── site-packages/ identical for both arches (pure Python)
  ├── app/           this repository (no tests, no dev tools)
  ├── systemd/       unit files
  └── bin/           install.sh, healthcheck.sh, rollback.sh (POSIX sh, works on 16.04)
```

Built in CI. Only the Python download differs per arch, so no ARM build machine is needed.
Smoke test both bundles in CI under QEMU user-mode emulation (`manage.py check`, `migrate` on a sample DB, test suite).

systemd compatibility: Ubuntu 16.04 ships systemd 229. Units use only directives available there
(`MemoryLimit=` rather than `MemoryMax=`; no `ProtectSystem=strict`).

### Update mechanism: pull, not push

Gateways sit behind NAT and the reverse SSH tunnel is only opened on demand, so pushing to 100+ units is fragile.
Instead each gateway runs `gateway-updater.timer` (daily, with random delay):

1. Download `manifest.json` from the cloud over HTTPS: version, channel, per-arch URL, SHA-256.
2. Verify the SHA-256 and an ECDSA signature with `openssl dgst -verify` (OpenSSL is present on 16.04+).
3. Extract to `/opt/gateway/releases/<version>/`.
4. `sqlite3` online backup of the DB.
5. `manage.py check` and `manage.py migrate` with the new release.
6. Atomically switch the symlink `/opt/gateway/current`, then restart the services.
7. Health check: both services active and a heartbeat published within 3 min.
8. Failure → switch the symlink back, restore the DB backup, restart, report `update_failed`.

Rollout uses **channels** in the manifest: `canary` (2–3 gateways per model) → `pilot` (10%) → `stable`.
Promote only after 7 days without errors in the heartbeats.

The reverse SSH tunnel stays as the manual fallback for broken units.

### One-time migration of each existing gateway (Phase 3)

Run over the existing autossh tunnel with `bootstrap.sh`, one gateway at a time:

1. Run `scripts/gateway_inventory.sh` and save the output.
2. Export data with the **old** code: `manage.py dumpdata wareApp auth --natural-foreign` (Django 2.2 on the old gateways).
3. Install the bundle and run `migrate` on a fresh SQLite DB, then `loaddata`.
4. Compare row counts per table and the latest `cumulative_consumption` per aisle group against PostgreSQL. **Abort on any mismatch.**
5. Stop and **disable** (do not remove) Celery, RabbitMQ and PostgreSQL. Start the new services.
6. Keep the PostgreSQL data for 30 days, so rollback is just re-enabling the old services.
7. Remove the old services only after 30 days of good heartbeats.

## 8. Phases

| Phase | Work | Exit criteria |
|---|---|---|
| **0. Inventory** | Run `scripts/gateway_inventory.sh` on every gateway. Build the fleet table (model, OS, glibc, RAM, disk, broker, bridge config, RTC battery, app version). | Every gateway accounted for; open questions in section 10 answered |
| **1. Code changes** | Fix blockers (section 9). Add `run_mqtt` management command, health/heartbeat, clock guard, SQLite settings, indexes, caches, retention/backup commands. Drop Celery/RabbitMQ/psycopg2. Split dev requirements. | Test suite green on SQLite. Tests for clock guard, backup and restore. |
| **2. Bundles + bench** | CI builds both bundles. Install on one N2+, one XU4, one C1+ **on the bench** with copies of real DBs. Replay a day of recorded MQTT traffic. | Same DB totals and cloud payloads as the legacy code. RAM within budget. Survives 20 power pulls with no lost committed reading. |
| **3. Canary** | Migrate 2–3 real gateways per model with `bootstrap.sh`. | 7 days of clean heartbeats; cloud totals match |
| **4. Fleet** | Migrate the rest by site, 5–10 per day. Updater handles later versions. | All gateways on the updater, old services disabled |
| **5. Cleanup** | Remove PostgreSQL/RabbitMQ/Celery after 30 days. Plan C1+ hardware replacement (EOL SoC). XU4 OS refresh optional (Armbian 24.04 with kernel 6.6 exists) during site visits. | |

## 9. Blockers to fix before any gateway gets this branch

1. **Migration `0004_add_office_site` inserts site 164 "office" and gateway `avc_office_office_000164_1` into every database.**
   Topics are built from `Site.objects.first()`, so any gateway whose real site id is greater than 164 would publish
   all its data under the office topics. Make the migration a no-op (keep the file so the migration graph stays valid)
   and stop relying on `first()`: store the gateway's own site/gateway id explicitly in settings or a single-row config table.
2. `warehouse/settings/integration.py` has an uncommitted real-looking DB password as a default. Do not commit it.
3. Rename `wareApp/energy/apparent_enery.py` → `apparent_energy.py`, and remove the empty `wareApp/tasks/` directory next to `wareApp/tasks.py` (packaging hygiene).

## 10. Open questions (answer in Phase 0)

- What serves MQTT on port 5003 on each model (mosquitto version?), and how do `/Acclivate/...` messages reach the cloud (mosquitto bridge config)?
- Does anything outside the gateway call port 8005 (cloud through the tunnel, a local dashboard)? Check access logs before switching the HTTP API off.
- Are openHAB and/or pymodbus running on every model, and how much RAM do they use? (They may be the largest process on the C1+.)
- Which gateways have RTC backup batteries fitted?
- Storage per unit: eMMC or microSD?
- How many gateways per model, and which can be reached through the tunnel today?

## Sources

- ODROID-N2+: [Hardkernel shop](https://www.hardkernel.com/shop/odroid-n2-with-4gbyte-ram), [CNX Software](https://www.cnx-software.com/2020/07/16/odroid-n2-plus-sbc-gets-amlogic-s922x-rev-c-processor-clocked-at-up-to-2-4-ghz/)
- ODROID-XU4: [CNX Software](https://www.cnx-software.com/2015/07/14/odroid-xu4-board-is-a-smaller-and-cheaper-version-of-odroid-xu3/), [Hackerboards](https://hackerboards.com/board/hardkernel-odroid-xu4), [Hardkernel Ubuntu 18.04 for XU4](https://hardkernel.com/blog-2/ubuntu-18-04-for-odroid-xu4), [Armbian XU4 (kernel 6.6, Ubuntu 24.04)](https://www.armbian.com/boards/odroidxu4)
- ODROID-C1+: [CNX Software](https://www.cnx-software.com/2015/08/11/odroid-c1-plus/), [Hackerboards](https://hackerboards.com/board/hardkernel-odroid-c1-plus), [Hardkernel C1 (discontinuation notice)](https://hardkernel.com/shop/odroid-c1), [Hardkernel Ubuntu 18.04 for C1](https://hardkernel.com/ko/tag/odroid-c1/)
- RTC: [Hardkernel RTC backup battery](https://hardkernel.com/shop/rtc-backup-battery)
- Python runtime: [python-build-standalone: running distributions (glibc 2.17 minimum)](https://docs.astral.sh/python-build-standalone/running/), [uv platform support (armv7 gnueabihf)](https://docs.astral.sh/uv/reference/policies/platforms/)
- Django: [Django 5.2 release notes (Python 3.10–3.14, PostgreSQL 14+)](https://docs.djangoproject.com/en/5.2/releases/5.2/), [Supported database versions](https://code.djangoproject.com/wiki/SupportedDatabaseVersions)
- Ansible target Python limits (why we don't depend on Ansible for 16.04): [ansible-core release and maintenance](https://docs.ansible.com/projects/ansible/latest/reference_appendices/release_and_maintenance.html)
