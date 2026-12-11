#!/usr/bin/env python3
"""Record CPU, RAM, temperature and storage writes of a gateway, per service.

Read-only: it only reads /proc and /sys, needs no sudo and no packages, and
runs on every board's own Python (3.5+), so the legacy code (Celery,
RabbitMQ, Postgres) and the optimized code can be measured the same way and
compared.

  # record every 60 s for 24 h (Ctrl-C or the duration ends it)
  python3 gateway-usage.py record --out usage.csv --interval 60 --hours 24
  # averages / 95th percentile / max per column, optionally a second file to compare
  python3 gateway-usage.py summary usage.csv [other.csv]

CPU % is of the whole board (all cores = 100 %). RAM per service is the sum
of RSS of its processes (shared pages counted once per process, so forked
servers such as Postgres read a little high). Disk writes are for the device
that holds /.
"""
import argparse
import csv
import os
import re
import socket
import sys
import time

# Service groups, matched in this order against "comm args".
GROUPS = [
    ("mqtt", re.compile(r"run_mqtt|celery")),
    ("api", re.compile(r"gunicorn|manage\.py runserver")),
    ("simulator", re.compile(r"openhab_script_simulation")),
    ("meter", re.compile(r"openhab_script|pymodbus")),
    ("mosquitto", re.compile(r"^mosquitto")),
    ("rabbitmq", re.compile(r"^(beam\.smp|epmd|erl_child_setup|inet_gethost)|rabbitmq")),
    ("postgres", re.compile(r"^postgres")),
    ("tunnel", re.compile(r"^(autossh|ssh) ")),
]
NAMES = [g for g, _ in GROUPS] + ["other"]
TICK = os.sysconf("SC_CLK_TCK")
PAGE_MB = os.sysconf("SC_PAGE_SIZE") / 1048576.0
NCPU = os.cpu_count() or 1


def read(path, default=""):
    try:
        with open(path, "rb") as f:
            return f.read().decode("utf-8", "replace")
    except (IOError, OSError):
        return default


def cpu_ticks():
    f = read("/proc/stat").split("\n")[0].split()[1:]
    vals = [int(x) for x in f]
    idle = vals[3] + (vals[4] if len(vals) > 4 else 0)
    return sum(vals[:8]), idle


def processes():
    """pid -> (group, cpu ticks, rss MB)"""
    out = {}
    me = os.getpid()
    for pid in os.listdir("/proc"):
        if not pid.isdigit() or int(pid) == me:
            continue
        stat = read("/proc/%s/stat" % pid)
        if not stat:
            continue
        comm = stat[stat.find("(") + 1 : stat.rfind(")")]
        rest = stat[stat.rfind(")") + 2 :].split()
        if comm.startswith("kworker") or rest[0] == "Z":
            continue
        ticks = int(rest[11]) + int(rest[12])  # utime + stime
        rss = int(rest[21]) * PAGE_MB
        args = read("/proc/%s/cmdline" % pid).replace("\0", " ").strip()
        text = "%s %s" % (comm, args)
        group = "other"
        for name, rx in GROUPS:
            if rx.search(text):
                group = name
                break
        out[pid] = (group, ticks, rss)
    return out


def meminfo():
    m = {}
    for line in read("/proc/meminfo").split("\n"):
        parts = line.split()
        if len(parts) >= 2:
            m[parts[0].rstrip(":")] = int(parts[1]) / 1024.0
    avail = m.get("MemAvailable", m.get("MemFree", 0))
    return m.get("MemTotal", 0) - avail, avail, m.get("SwapTotal", 0) - m.get("SwapFree", 0)


def root_disk():
    dev = ""
    for line in read("/proc/self/mounts").split("\n"):
        f = line.split()
        if len(f) > 1 and f[1] == "/":
            dev = os.path.basename(os.path.realpath(f[0]))
    return dev


def sectors_written(dev):
    for line in read("/proc/diskstats").split("\n"):
        f = line.split()
        if len(f) > 9 and f[2] == dev:
            return int(f[9])
    return 0


def temp_c():
    t = read("/sys/class/thermal/thermal_zone0/temp").strip()
    return round(int(t) / 1000.0, 1) if t.isdigit() else ""


def code_version():
    for d in ("/home/odroid/gateway-latest-code/wh-project",):
        v = read(d + "/VERSION")
        m = re.search(r"^version=(.*)$", v, re.M)
        if m:
            return m.group(1)
        if os.path.isdir(d + "/deploy/gateway"):
            return "optimized (no VERSION file)"
        if os.path.isdir(d):
            return "legacy"
    return "unknown"


def record(a):
    header = [
        "time",
        "cpu_total_pct",
        "load1",
        "mem_used_mb",
        "mem_avail_mb",
        "swap_used_mb",
        "temp_c",
        "disk_write_kb_s",
    ]
    for g in NAMES:
        header += [g + "_cpu_pct", g + "_rss_mb", g + "_procs"]
    new = not os.path.exists(a.out) or os.path.getsize(a.out) == 0
    f = open(a.out, "a")
    w = csv.writer(f)
    if new:
        f.write(
            "# host=%s model=%s kernel=%s code=%s interval=%ss cpus=%d\n"
            % (
                socket.gethostname(),
                read("/proc/device-tree/model").strip("\0\n ") or "?",
                os.uname()[2],
                code_version(),
                a.interval,
                NCPU,
            )
        )
        w.writerow(header)
    disk = root_disk()
    end = time.time() + a.hours * 3600 if a.hours else None
    t0, i0 = cpu_ticks()
    p0 = processes()
    s0 = sectors_written(disk)
    last = time.time()
    try:
        while end is None or time.time() < end:
            time.sleep(a.interval)
            t1, i1 = cpu_ticks()
            p1 = processes()
            s1 = sectors_written(disk)
            now = time.time()
            dt_ticks = float(max(t1 - t0, 1))
            groups = dict((g, [0.0, 0.0, 0]) for g in NAMES)
            for pid, (g, ticks, rss) in p1.items():
                prev = p0.get(pid)
                used = ticks - prev[1] if prev else 0
                groups[g][0] += used
                groups[g][1] += rss
                groups[g][2] += 1
            used, avail, swap = meminfo()
            row = [
                time.strftime("%Y-%m-%d %H:%M:%S"),
                round(100.0 * (1 - (i1 - i0) / dt_ticks), 1),
                read("/proc/loadavg").split()[0],
                round(used, 1),
                round(avail, 1),
                round(swap, 1),
                temp_c(),
                round((s1 - s0) * 0.5 / max(now - last, 1e-3), 1),
            ]
            for g in NAMES:
                c, r, n = groups[g]
                row += [round(100.0 * c / dt_ticks, 2), round(r, 1), n]
            w.writerow(row)
            f.flush()
            t0, i0, p0, s0, last = t1, i1, p1, s1, now
    except KeyboardInterrupt:
        pass
    f.close()


def load(path):
    meta = ""
    with open(path) as f:
        lines = []
        for line in f:
            if line.startswith("#"):
                meta = line[1:].strip()
            else:
                lines.append(line)
    rows = list(csv.DictReader(lines))
    return meta, rows


def stats(vals):
    vals = sorted(vals)
    if not vals:
        return ("", "", "")
    p95 = vals[min(len(vals) - 1, int(round(0.95 * (len(vals) - 1))))]
    return (round(sum(vals) / len(vals), 2), p95, vals[-1])


def summary(a):
    files = [load(p) for p in a.files]
    for p, (meta, rows) in zip(a.files, files):
        span = "%s .. %s" % (rows[0]["time"], rows[-1]["time"]) if rows else "no samples"
        print("%s: %s\n  %d samples, %s" % (p, meta, len(rows), span))
    cols = ["cpu_total_pct", "load1", "mem_used_mb", "temp_c", "disk_write_kb_s"]
    for g in NAMES:
        cols += [g + "_cpu_pct", g + "_rss_mb"]
    head = "%-22s" % "column" + "".join("%32s" % ("avg / p95 / max  [%d]" % (i + 1)) for i in range(len(files)))
    print("\n" + head)
    for c in cols:
        cells = []
        shown = False
        for _, rows in files:
            vals = []
            for r in rows:
                try:
                    vals.append(float(r.get(c, "")))
                except ValueError:
                    pass
            avg, p95, mx = stats(vals)
            shown = shown or bool(vals and mx)
            cells.append("%32s" % ("%s / %s / %s" % (avg, p95, mx) if vals else "-"))
        if shown:
            print("%-22s" % c + "".join(cells))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("record")
    r.add_argument("--out", required=True)
    r.add_argument("--interval", type=int, default=60)
    r.add_argument("--hours", type=float, default=24, help="0 = until stopped")
    s = sub.add_parser("summary")
    s.add_argument("files", nargs="+")
    a = ap.parse_args()
    if a.cmd == "record":
        record(a)
    elif a.cmd == "summary":
        summary(a)
    else:
        ap.print_help()
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
