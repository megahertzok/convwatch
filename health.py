"""How this computer is doing: processor, memory, disk, network and temperature, now and over the last three months.

Everything is read from /proc and /sys every ten seconds. One line a minute is kept, and written every five minutes to spare the SD card.
"""
import collections, os, shutil, time

import alerts
from core import DATA, db, live, lock, log, q, settings

EVERY, FINE, KEEP = 10, 2 * 86400, 92 * 86400  # minutes are kept for two days, then quarter hours
now, using, low = {}, [], []  # the latest reading, what uses it, and what runs low
pending = []
fresh = collections.deque(maxlen=60)  # ten minutes
COLS = ("cpu", "top", "mem", "disk", "rx", "tx", "temp")

with db:
    db.execute("CREATE TABLE IF NOT EXISTS health(at INTEGER PRIMARY KEY, cpu REAL, top REAL, mem REAL, disk REAL, rx REAL, tx REAL, temp REAL)")


def text(path):
    try:
        with open(path) as f:
            return f.read()
    except (OSError, UnicodeDecodeError):
        return ""


def ports():
    """Real network ports. Tunnels and bridges would count the same data twice."""
    names = [n for n in os.listdir("/sys/class/net") if n != "lo"] if os.path.isdir("/sys/class/net") else []
    return [n for n in names if os.path.exists(f"/sys/class/net/{n}/device")] or names


def counters():
    cpu = [int(x) for x in text("/proc/stat").split("\n", 1)[0].split()[1:9]]
    net = [sum(int(text(f"/sys/class/net/{n}/statistics/{k}_bytes") or 0) for n in ports()) for k in ("rx", "tx")]
    return time.monotonic(), sum(cpu), cpu[3] + cpu[4], net


def temperature():
    base, found = "/sys/class/thermal", []
    for z in os.listdir(base) if os.path.isdir(base) else []:
        v = text(f"{base}/{z}/temp").strip()
        if z.startswith("thermal_zone") and v.lstrip("-").isdigit() and 0 < int(v) < 150000:
            found.append((0 if "cpu" in text(f"{base}/{z}/type").lower() or "pkg" in text(f"{base}/{z}/type").lower() else 1, int(v) / 1000))
    return round(min(found)[1], 1) if found else None


def weak_power():
    """A Raspberry Pi notes when its supply cannot keep the voltage up."""
    v = text("/sys/devices/platform/soc/soc:firmware/get_throttled").strip()
    try:
        return bool(int(v, 16) & 1)
    except ValueError:
        return False


WHO = (("dsd-neo", "Decoders"), ("cwtuner", "Receivers"), ("cwtones", "Decoders"), ("whisper", "Transcripts"), ("cloudflared", "Remote access"))
last_ticks = {}


def programs(total):
    """What ConvWatch's own parts use, by name. `total` is all processor time that passed."""
    out, ticks, page = {}, {}, os.sysconf("SC_PAGE_SIZE")
    for pid in filter(str.isdigit, os.listdir("/proc")):
        s = text(f"/proc/{pid}/stat")
        name, _, rest = s.partition("(")[2].rpartition(")")
        kind = "Web server and storage" if int(pid) == os.getpid() else next((v for k, v in WHO if name.startswith(k)), None)
        if not kind or not rest:
            continue
        f = rest.split()
        ticks[pid] = int(f[11]) + int(f[12])
        c = out.setdefault(kind, [0, 0])
        c[0] += max(0, ticks[pid] - last_ticks.get(pid, ticks[pid])) / total * 100 if total else 0
        c[1] += int(f[21]) * page
    last_ticks.clear()
    last_ticks.update(ticks)
    return [{"name": k, "cpu": round(c, 1), "ram": m} for k, (c, m) in sorted(out.items(), key=lambda x: -x[1][0])]


def read(old, new):
    m = {k: int(v.split()[0]) * 1024 for k, _, v in (x.partition(":") for x in text("/proc/meminfo").splitlines()) if v.strip()}
    d, sec, total = shutil.disk_usage(DATA), max(.1, new[0] - old[0]), new[1] - old[1]
    return {"at": int(time.time()), "cpu": round(100 * (1 - (new[2] - old[2]) / total), 1) if total > 0 else 0, "mem": round(100 * (1 - m["MemAvailable"] / m["MemTotal"]), 1),
            "disk": round(100 * d.used / (d.used + d.free), 1), "rx": max(0, round((new[3][0] - old[3][0]) / sec)), "tx": max(0, round((new[3][1] - old[3][1]) / sec)), "temp": temperature(),
            "ram": m["MemTotal"], "ram_free": m["MemAvailable"], "swap": m.get("SwapTotal", 0) - m.get("SwapFree", 0), "size": d.used + d.free, "free": d.free}


# What counts as low, when it starts and when it is over again. The gap keeps it from flickering.
def judge(have):
    out, mean = [], lambda k: sum(x[k] for x in fresh) / len(fresh)
    long = len(fresh) >= 30  # five minutes: a short burst is normal
    on = lambda k, start, stop: start or k in have and stop
    free = now["free"]
    if on("disk", free < max(2e9, now["size"] * .05), free < max(2.5e9, now["size"] * .07)):
        out.append(("disk", "The disk is almost full", f"{free / 1e9:.1f} GB is free. ConvWatch deletes its oldest recordings when less than 1 GB is left. Lower the storage limits, or free up space."))
    if long and on("mem", mean("mem") > 90, mean("mem") > 85):
        out.append(("mem", "Memory is running low", f"{now['ram_free'] / 1e6:.0f} MB is free. Programs may be stopped when it runs out. Use a smaller speech model or fewer channels."))
    if long and on("cpu", mean("cpu") > 90, mean("cpu") > 80):
        out.append(("cpu", "The processor is overloaded", "It has been over 90% busy for minutes. Calls can break up. Use fewer channels, a faster speech model, or transcripts for fewer talkgroups."))
    if now["temp"] and on("temp", now["temp"] >= 80, now["temp"] >= 75):
        out.append(("temp", "The computer is too hot", f"It is {now['temp']:.0f} °C. A Raspberry Pi slows itself down from 80 °C. Give it a heatsink, a fan or more air."))
    if weak_power():
        out.append(("power", "The power supply is too weak", "The voltage drops too low, which causes USB dropouts and crashes. Use the official power supply and a short cable."))
    return [{"what": a, "title": b, "text": c} for a, b, c in out]


def flush():
    rows, pending[:] = list(pending), []
    with lock:
        db.executemany(f"INSERT OR REPLACE INTO health(at,{','.join(COLS)}) VALUES({','.join('?' * 8)})", rows)


def thin(t):
    """Turn minutes older than two days into quarter hours, and drop what is older than three months."""
    edge = int(t - FINE) // 900 * 900
    with lock, db:
        db.execute("DELETE FROM health WHERE at<?", (int(t) - KEEP,))
        rows = db.execute("SELECT at/900*900 AS b, AVG(cpu),MAX(top),AVG(mem),AVG(disk),AVG(rx),AVG(tx),AVG(temp) FROM health WHERE at<? GROUP BY b HAVING COUNT(*)>1", (edge,)).fetchall()
        for r in rows:
            r = tuple(r)
            db.execute("DELETE FROM health WHERE at>=? AND at<?", (r[0], r[0] + 900))
            db.execute("INSERT INTO health VALUES(?,?,?,?,?,?,?,?)", r)


def tick(minute):
    warned = {x["what"] for x in low}
    fresh.append(dict(now))
    found = judge(warned)
    kinds = {x["what"] for x in found}
    low[:] = found
    if kinds != warned:
        live.send({"t": "settings"})
    for x in found:
        if x["what"] not in warned and alerts.once(("health", x["what"]), 6 * 3600):
            alerts.send("health", x["title"], x["text"], None, "The ConvWatch computer needs attention", problem=x["what"])
    minute.append(dict(now))
    if len(minute) >= 60 // EVERY:
        avg = lambda k: None if any(x[k] is None for x in minute) else round(sum(x[k] for x in minute) / len(minute), 1)
        pending.append((minute[-1]["at"], avg("cpu"), max(x["cpu"] for x in minute), *(avg(k) for k in COLS[2:])))
        minute.clear()
        if len(pending) >= 5:
            flush()


def loop():
    minute, thinned = [], 0
    try:
        old = counters()
    except (OSError, ValueError, IndexError) as e:
        return log("health:", repr(e))
    while True:
        time.sleep(EVERY)
        try:
            new = counters()
            now.update(read(old, new))
            using[:] = programs(new[1] - old[1])
            old = new
            tick(minute)
            if time.time() - thinned > 21600:
                thinned = time.time()
                thin(thinned)
        except Exception as e:  # one odd reading must not end the thread
            log("health:", repr(e))


# ---------------------------------------------------------------- for the web page
def history(hours):
    """At most about 240 points. Averages, with the busiest minute of the processor kept beside them."""
    t = int(time.time())
    step = max(60, int(hours * 3600 / 240) // 60 * 60)
    lo = t - int(hours * 3600)
    boxes = collections.defaultdict(list)
    for r in [tuple(r.values()) for r in q("SELECT * FROM health WHERE at>=? ORDER BY at", lo)] + [r for r in list(pending) if r[0] >= lo]:
        boxes[r[0] // step].append(r)
    out = []
    for b, rows in sorted(boxes.items()):
        col = lambda i: [r[i] for r in rows if r[i] is not None]
        out.append([b * step, *(None if not col(i) else round(max(col(i)) if i == 2 else sum(col(i)) / len(col(i)), 1) for i in range(1, 8))])
    return {"from": lo, "to": t, "step": max(step, 900 if hours > 48 else 60), "rows": out}


def about():
    up = float((text("/proc/uptime") or "0").split()[0])
    name = text("/proc/device-tree/model").strip("\0\n ")
    if not name:
        name = next((x.partition(":")[2].strip() for x in text("/proc/cpuinfo").splitlines() if x.startswith("model name")), os.uname().machine)
    system = next((x.partition("=")[2].strip('"') for x in text("/etc/os-release").splitlines() if x.startswith("PRETTY_NAME=")), "Linux")
    return {"name": name, "system": system, "cores": os.cpu_count(), "up": int(up)}


def shown(hours, used):
    room = now.get("free", 0) + used - 1e9
    return {"now": dict(now), "using": list(using), "low": list(low), "about": about(), "history": history(hours),
            "tight": round(max(0, room) / 1e9, 1) if now and settings["max_gb"] * 1e9 > room else None}
