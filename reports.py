"""The numbers behind the Reports page and the weekly summary."""
import threading, time

import alerts
from core import P, keys, log, names, q, read_json, settings, write_private


KERCHUNK = 1500  # milliseconds: keyed up with no time to say anything


def summary(lo, hi, seen="1=1", args=(), undecoded="0", n=None):
    """What was heard between two times, as one person may see it: seen and args limit the calls."""
    n = n or names()
    w, a = f"start>=? AND start<? AND {seen}", [lo, hi, *args]
    voice = f"{w} AND kind NOT IN ('signal','data','control') AND NOT {undecoded}"
    mark = lambda t, i: n[t].get(i, "")
    total = lambda lo, hi: q(f"SELECT COUNT(*) AS calls, COALESCE(SUM(ms),0) AS ms, COUNT(DISTINCT NULLIF(src,0)) AS radios FROM calls WHERE {voice}", lo, hi, *args)[0]
    grid = [[0] * 24 for _ in range(7)]
    for r in q(f"SELECT CAST(strftime('%w',start,'unixepoch','localtime') AS INT) AS d, CAST(strftime('%H',start,'unixepoch','localtime') AS INT) AS h, COUNT(*) AS n FROM calls WHERE {voice} GROUP BY d,h", *a):
        grid[(r["d"] + 6) % 7][r["h"]] = r["n"]
    tgs = q(f"SELECT tgt AS id, COUNT(*) AS calls, COALESCE(SUM(ms),0) AS ms, COUNT(DISTINCT src) AS radios, SUM(enc) AS enc FROM calls WHERE {voice} AND NOT to_radio AND tgt>0 GROUP BY tgt ORDER BY calls DESC LIMIT 15", *a)
    radios = q(f"SELECT src AS id, proto='Analog' AS mdc, COUNT(*) AS calls, COALESCE(SUM(ms),0) AS ms, MAX(start) AS last FROM calls WHERE {voice} AND src>0 GROUP BY src, mdc ORDER BY calls DESC LIMIT 15", *a)
    first = q(f"SELECT src AS id, proto='Analog' AS mdc, COUNT(*) AS calls, MIN(start) AS first FROM calls WHERE start<? AND {seen} AND src>0 AND kind NOT IN ('signal','data','control') AND NOT {alerts.unlisted()} GROUP BY src, mdc HAVING first>=? ORDER BY calls DESC LIMIT 30", hi, *args, lo)
    card = q(f"""SELECT src AS id, proto='Analog' AS mdc, COUNT(*) AS calls, COALESCE(SUM(ms),0) AS ms, MAX(ms) AS longest,
        SUM(ms>0 AND ms<{KERCHUNK}) AS kerchunks, SUM(emergency) AS emergencies, SUM(COALESCE(flags,'')!='') AS flagged, AVG(errs) AS errs
        FROM calls WHERE {voice} AND src>0 GROUP BY src, mdc ORDER BY calls DESC LIMIT 40""", *a)
    for r in radios + first + card:
        r["type"] = "mdc" if r.pop("mdc") else "radio"
        r["name"] = mark(r["type"], r["id"])
    for r in tgs:
        r["name"] = mark("tg", r["id"])
    flags = {f: 0 for f in alerts.FLAGS}
    for r in q(f"SELECT flags, COUNT(*) AS n FROM calls WHERE {w} AND flags!='' GROUP BY flags", *a):
        for f in r["flags"].split(","):
            if f in flags:
                flags[f] += r["n"]
    return {"from": lo, "to": hi, "total": total(lo, hi), "before": total(lo - (hi - lo), lo), "grid": grid, "talkgroups": tgs, "radios": radios, "card": card, "new": first, "flags": flags,
            "emergencies": q(f"SELECT id,start,src,tgt,to_radio,kind,proto,chan FROM calls WHERE {w} AND emergency ORDER BY start DESC LIMIT 50", *a),
            "missed": [{**r, "name": keys.get(f"{r['kid'] or 0:04X}", {}).get("label", "")} for r in
                       q(f"SELECT kid, COUNT(*) AS calls FROM calls WHERE {w} AND enc AND {undecoded} GROUP BY kid ORDER BY calls DESC LIMIT 10", *a)]}


def air(ms):
    return f"{ms / 3.6e6:.1f} hours" if ms >= 3.6e6 else f"{round(ms / 60000)} minutes"


DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def as_text(d):
    show = lambda r: r["name"] or str(r["id"])
    t, b = d["total"], d["before"]
    change = f", {'up' if t['calls'] >= b['calls'] else 'down'} {abs(round((t['calls'] - b['calls']) / b['calls'] * 100))}% from the week before" if b["calls"] else ""
    out = [f"{t['calls']} calls and {air(t['ms'])} of audio from {t['radios']} radios{change}."]
    n, day, hour = max((n, -i, -h) for i, row in enumerate(d["grid"]) for h, n in enumerate(row))
    if n:
        out.append(f"Busiest hour: {DAYS[-day]} at {-hour}:00, {n} calls.")
    if d["talkgroups"]:
        out.append("Busiest talkgroups: " + ", ".join(f"{show(r)} ({r['calls']})" for r in d["talkgroups"][:3]) + ".")
    if d["radios"]:
        out.append("Busiest radios: " + ", ".join(f"{show(r)} ({r['calls']})" for r in d["radios"][:3]) + ".")
    worst = max(d.get("card", []), key=lambda r: r["kerchunks"] or 0, default=None)
    if worst and worst["kerchunks"]:
        out.append(f"Most kerchunks: {show(worst)} ({worst['kerchunks']}).")
    out.append(f"Emergencies: {len(d['emergencies'])}.")
    out += [f"{alerts.FLAGS[f]}: {n} calls." for f, n in d["flags"].items() if n]
    if d["new"]:
        out.append(f"Radios heard for the first time: {len(d['new'])}{' or more' if len(d['new']) == 30 else ''}.")
    if settings["public_host"]:
        out.append(f"https://{settings['public_host']}/#reports")
    return "\n".join(out)


def weekly_loop(undecoded):
    if not read_json(P("report.json"), {}).get("sent"):  # new here: start with the next one, not with an empty week
        write_private(P("report.json"), '{"sent": %d}' % time.time())
    while True:
        time.sleep(30)
        try:
            now = time.localtime()
            due = time.mktime((now.tm_year, now.tm_mon, now.tm_mday - (now.tm_wday - settings["report_day"]) % 7, settings["report_hour"], 0, 0, 0, 0, -1))
            last = read_json(P("report.json"), {}).get("sent", 0)
            if due <= time.time() < due + 43200 and last < due:  # late is fine after a power cut, half a day late is not
                write_private(P("report.json"), '{"sent": %d}' % time.time())
                end = time.mktime((now.tm_year, now.tm_mon, now.tm_mday, 0, 0, 0, 0, 0, -1))
                d = time.localtime(end)
                begin = time.mktime((d.tm_year, d.tm_mon, d.tm_mday - 7, 0, 0, 0, 0, 0, -1))
                name = settings["department"] or "ConvWatch"
                alerts.send("report", f"{name}: week of {time.strftime('%b %-d', time.localtime(begin))}", as_text(summary(int(begin), int(end), undecoded=undecoded)))
        except Exception as e:
            log("report:", repr(e))


def start(undecoded):
    threading.Thread(target=weekly_loop, args=(undecoded,), daemon=True).start()
