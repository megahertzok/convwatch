"""Calls and notes that belong together, and the package someone can hand over."""
import csv, html, io, re, time, wave, zipfile

import users
from core import Bad, db, lock, names, plain_audio, q, rec_path, ring, settings

with db:
    db.executescript("""CREATE TABLE IF NOT EXISTS incidents(id INTEGER PRIMARY KEY, name TEXT, made INTEGER, by TEXT, closed INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS incident_items(id INTEGER PRIMARY KEY, incident INTEGER, at INTEGER, call_id INTEGER, by TEXT, added INTEGER, text TEXT, UNIQUE(incident, call_id));
CREATE INDEX IF NOT EXISTS incident_calls ON incident_items(call_id);""")

MOST = 1000
HELD = "id IN (SELECT call_id FROM incident_items WHERE call_id IS NOT NULL)"  # cleanup leaves these alone
COLS = "id,start,ms,src,tgt,kind,to_radio,emergency,enc,alg,kid,proto,slot,tone,talker,chan,flags,keep,wav IS NOT NULL AS has_audio,clean=1 AS cleaned,sealed,morse,(SELECT clear(text) FROM texts WHERE call_id=calls.id) AS text"


def find(i):
    r = q("SELECT * FROM incidents WHERE id=?", int(i)) if str(i).isdigit() and len(str(i)) < 16 else []
    if not r:
        raise Bad("That incident was deleted.")
    return r[0]


def listing():
    return q("""SELECT i.*, COUNT(c.id) AS calls, COUNT(t.id)-COUNT(t.call_id) AS notes, MIN(c.start) AS first, MAX(c.start) AS last FROM incidents i
        LEFT JOIN incident_items t ON t.incident=i.id LEFT JOIN calls c ON c.id=t.call_id GROUP BY i.id ORDER BY i.closed, i.id DESC""")


def detail(i, role):
    """Calls a role may not hear are only counted. Notes are seen by everyone who may open incidents."""
    d = find(i)
    items = q("SELECT * FROM incident_items WHERE incident=? ORDER BY at,id", d["id"])
    w, args = users.visible(role)
    calls = {r["id"]: r for r in q(f"SELECT {COLS} FROM calls WHERE id IN (SELECT call_id FROM incident_items WHERE incident=?) AND {w}", d["id"], *args)}
    there = {r["id"] for r in q("SELECT id FROM calls WHERE id IN (SELECT call_id FROM incident_items WHERE incident=?)", d["id"])}
    if not users.may(role, "recordings"):
        for c in calls.values():
            c["text"], c["morse"], c["has_audio"] = None, None, 0
    out = [{"item": x["id"], "at": x["at"], "by": x["by"], "note": ring.clear(x["text"]) or "Locked recap. Unlock the encryption keys to read it."} if x["call_id"] is None else {"item": x["id"], "at": x["at"], "call": calls[x["call_id"]]}
           for x in items if x["call_id"] is None or x["call_id"] in calls]
    return {**d, "items": out, "hidden": sum(x["call_id"] in there and x["call_id"] not in calls for x in items)}


def save(b, who):
    name = re.sub(r"\s+", " ", str(b.get("name", ""))).strip()[:80]
    if not name:
        raise Bad("Give the incident a name.")
    if b.get("id"):
        q("UPDATE incidents SET name=?,closed=? WHERE id=?", name, int(bool(b.get("closed"))), find(b["id"])["id"])
        return int(b["id"])
    with lock:
        return db.execute("INSERT INTO incidents(name,made,by) VALUES(?,?,?)", (name, int(time.time()), who)).lastrowid


def add(b, who, role):
    """By call, or everything recorded on a channel or talkgroup between two times. Only what this person may see."""
    w, args = users.visible(role)
    if b.get("from") is not None:
        lo, hi = (int(b[k]) if str(b.get(k)).isdigit() and len(str(b[k])) < 12 else 0 for k in ("from", "to"))
        if not lo < hi:
            raise Bad("The end has to be after the start.")
        more, extra = "start>=? AND start<=? AND kind NOT IN ('data','control')", [lo, hi]
        for k, col in (("chan", "chan=?"), ("tg", "NOT to_radio AND tgt=?")):
            if str(b.get(k) or "").isdigit():
                more += " AND " + col
                extra.append(int(b[k]))
    else:
        ids = [int(x) for x in (b.get("ids") or [])[:MOST] if str(x).isdigit() and len(str(x)) < 16]
        more, extra = f"id IN ({users.marks(ids)})", ids
    rows = q(f"SELECT id,start FROM calls WHERE {more} AND {w} ORDER BY start LIMIT {MOST + 1}", *extra, *args)
    if not rows:
        raise Bad("No calls there.")
    i = find(b["id"])["id"] if b.get("id") else None
    have = q("SELECT COUNT(*) AS n FROM incident_items WHERE incident=? AND call_id IS NOT NULL", i)[0]["n"] if i else 0
    if have + len(rows) > MOST:
        raise Bad(f"An incident holds {MOST} calls at most. Choose a shorter time.")
    i = i or save(b, who)
    before = db.total_changes
    with lock:
        db.executemany("INSERT OR IGNORE INTO incident_items(incident,at,call_id,by,added) VALUES(?,?,?,?,?)", [(i, r["start"], r["id"], who, int(time.time())) for r in rows])
    return {"id": i, "added": db.total_changes - before}


def note(b, who):
    text = str(b.get("text", "")).strip()[:4000]
    if not text:
        raise Bad("Write something first.")
    at = int(b["at"]) if str(b.get("at") or "").isdigit() and len(str(b["at"])) < 12 else int(time.time())
    q("INSERT INTO incident_items(incident,at,by,added,text) VALUES(?,?,?,?,?)", find(b.get("id"))["id"], at, who, int(time.time()), text)


def remove(i):
    i = find(i)["id"]
    q("DELETE FROM incident_items WHERE incident=?", i)
    q("DELETE FROM incidents WHERE id=?", i)


STYLE = """body{font:16px/1.5 system-ui,sans-serif;max-width:860px;margin:32px auto;padding:0 20px;color:#1c2321;background:#fff}h1{margin:0 0 4px}header p{margin:0;color:#5c6663}
section{border-top:1px solid #d9dfdc;padding:14px 0;display:grid;grid-template-columns:150px 1fr;gap:4px 18px;break-inside:avoid}time{color:#5c6663;font-variant-numeric:tabular-nums}
section>div>*{margin:0 0 6px}.note{background:#fff8e1}.note time,.note div{padding-left:10px}.bad{color:#b3261e;font-weight:600}small{color:#5c6663}audio{width:100%;height:36px}footer{margin-top:24px;color:#5c6663;font-size:14px}
@media print{audio{display:none}}@media(max-width:560px){section{grid-template-columns:1fr}}"""


def package(f, i, role, safe):
    """A zip that opens on any computer without ConvWatch: a page to read and play, the recordings, and a spreadsheet."""
    d, n = detail(i, role), names()
    e, chan = html.escape, {c["id"]: c["name"] for c in settings["channels"]}
    clock = lambda t: time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))
    page, sheet, k = [], io.StringIO(), 0
    table = csv.writer(sheet)
    table.writerow(["time", "type", "from", "from_id", "to", "to_id", "channel", "seconds", "emergency", "encrypted", "recording", "text"])
    with zipfile.ZipFile(f, "w", zipfile.ZIP_DEFLATED, compresslevel=3) as z:
        for x in d["items"]:
            if "note" in x:
                page.append('<section class="note"><time>' + clock(x["at"]) + "</time><div><p>" + e(x["note"]).replace("\n", "<br>") + "</p><small>Note by " + e(x["by"]) + "</small></div></section>")
                table.writerow([clock(x["at"]), "note", safe(x["by"])] + [""] * 8 + [safe(x["note"])])
                continue
            c, analog = x["call"], x["call"]["proto"] == "Analog"
            who = n["mdc" if analog else "radio"].get(c["src"]) or (f"Radio {c['src']}" if c["src"] else "No ID")
            to = (n["radio" if c["to_radio"] else "tg"].get(c["tgt"]) or str(c["tgt"])) if c["tgt"] else ""
            file, path = "", None
            if c["has_audio"]:
                path = rec_path(q("SELECT wav FROM calls WHERE id=?", c["id"])[0]["wav"])
            if path:
                k += 1
                file = f"recordings/{k:03d} " + time.strftime("%Y-%m-%d %H%M%S ", time.localtime(c["start"])) + re.sub(r"[^A-Za-z0-9 _-]", "", who).strip()[:40] + ".wav"
                buf = io.BytesIO()
                with wave.open(buf, "wb") as out:
                    out.setnchannels(1)
                    out.setsampwidth(2)
                    out.setframerate(8000)
                    out.writeframes(plain_audio(path))
                z.writestr(file, buf.getvalue())
            what = "alarm button" if c["kind"] == "signal" and c["emergency"] else c["kind"]
            length = round((c["ms"] or 0) / 1000, 1)
            facts = ", ".join(y for y in (chan.get(c["chan"], ""), what, str(length) + " seconds" if length else "", "encrypted" if c["enc"] else "") if y)
            page.append("<section><time>" + clock(c["start"]) + "</time><div><p><b>" + e(who) + "</b>" + (" to " + e(to) if to else "")
                        + (' <span class="bad">EMERGENCY</span>' if c["emergency"] else "") + "</p><small>" + e(facts) + "</small>"
                        + ('<audio controls preload="none" src="' + e(file) + '"></audio>' if file else "")
                        + ("<p><b>Morse code</b> " + e(c["morse"]) + "</p>" if c["morse"] else "")
                        + ("<p>&ldquo;" + e(c["text"]) + "&rdquo;</p>" if c["text"] else "") + "</div></section>")
            table.writerow([clock(c["start"]), what, safe(who), c["src"] or "", safe(to), c["tgt"] or "", safe(chan.get(c["chan"], "")), length,
                            "yes" if c["emergency"] else "", "yes" if c["enc"] else "", file, safe(c["text"] or (f"Morse code: {c['morse']}" if c["morse"] else ""))])
        site = settings["department"] or "ConvWatch"
        left = f" {d['hidden']} more calls are not included, because the person who exported this may not hear them." if d["hidden"] else ""
        z.writestr("incident.html", f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>{e(d["name"])}</title><style>{STYLE}</style>'
                   f'<header><h1>{e(d["name"])}</h1><p>{e(site)}. Started by {e(d["by"])} on {clock(d["made"])}.</p></header>{"".join(page)}'
                   f"<footer>Exported {clock(time.time())}.{left} Transcripts are made by a computer and contain mistakes. The recording is what counts.</footer></html>")
        z.writestr("calls.csv", "\ufeff" + sheet.getvalue())
    return re.sub(r"[^A-Za-z0-9 _-]", "", d["name"]).strip() or "Incident"
