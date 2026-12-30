"""Many recordings at once: count them, hand them over as one zip, or delete them."""
import csv, io, os, re, time, zipfile

import incidents, users
from core import NAME_TYPES, Bad, db, drop_clean, lock, names, q, rec_path, settings, sound

HELD = f"(keep OR {incidents.HELD})"  # starred or part of an incident: only a person who opens that one call can delete it


def radio(text):
    """One exact radio, never a partial match: this decides what gets deleted. 'MDC 1A2B', an ID, or its full name."""
    if m := re.fullmatch(r"mdc[ :]*([0-9a-f]{1,4})", text, re.I):
        return "(proto='Analog' AND src=?)", [int(m[1], 16)]
    if text.isdigit() and len(text) < 9:
        return "(proto!='Analog' AND src=?)", [int(text)]
    hit = [(t, i) for t in ("radio", "mdc") for i, n in names()[t].items() if n.lower() == text.lower()]
    if not hit:
        raise Bad(f"No radio is called {text[:60]}. Use its full name, its ID, or MDC and four hex digits.")
    part = lambda t: f"(proto{'=' if t == 'mdc' else '!='}'Analog' AND src=?)"
    return "(" + " OR ".join(part(t) for t, _ in hit) + ")", [i for _, i in hit]


def choose(f, role):
    """SQL for the calls that fit a filter and that this role may see."""
    base, args = users.visible(role)
    where, g = [base], lambda k: str(f.get(k) or "").strip()
    for k, sql in (("chan", "chan=?"), ("tg", "tgt=? AND NOT to_radio AND proto!='Analog'"), ("from", "start>=?"), ("to", "start<?"), ("upto", "id<=?")):
        if g(k):
            if not g(k).isdigit() or len(g(k)) > 15:
                raise Bad("That filter is not a number.")
            where.append(sql)
            args.append(int(g(k)))
    if g("radio"):
        sql, more = radio(g("radio"))
        where.append(sql)
        args += more
    return " AND ".join(where), args


def count(f, role):
    """What a download or a deletion with this filter would cover. 'upto' pins the answer, so calls that arrive later stay out."""
    w, args = choose(f, role)
    top = q("SELECT COALESCE(MAX(id),0) AS n FROM calls")[0]["n"]
    out = {"upto": top, "recordings": 0, "bytes": 0, "ms": 0, "held": 0, "held_bytes": 0, "first": None, "last": None}
    for r in q(f"SELECT wav,ms,start,{HELD} AS held FROM calls WHERE wav IS NOT NULL AND id<=? AND {w} ORDER BY start", top, *args):
        path = rec_path(r["wav"])
        size = os.path.getsize(path) if path else 0
        out["recordings"] += 1
        out["bytes"] += size
        out["ms"] += r["ms"] or 0
        out["held"] += r["held"]
        out["held_bytes"] += size * r["held"]
        out["first"], out["last"] = out["first"] or r["start"], r["start"]
    out["calls"] = q(f"SELECT COUNT(*) AS n FROM calls WHERE id<=? AND NOT {HELD} AND {w}", top, *args)[0]["n"]
    return out


def delete(f, role, log=False):
    """Remove recordings, and with log the calls themselves. Returns how many of each. Kept ones and incidents stay."""
    if not str(f.get("upto") or "").isdigit():
        raise Bad("Look at what will be deleted first.")
    w, args = choose(f, role)
    ids = [r["id"] for r in q(f"SELECT id FROM calls WHERE {w} AND NOT {HELD}" + ("" if log else " AND wav IS NOT NULL"), *args)]
    gone = {"recordings": 0, "calls": 0}
    for k in range(0, len(ids), 200):  # in parts, so receiving never waits long for the database
        part = ids[k:k + 200]
        marks = users.marks(part)
        with lock:
            rows = q(f"SELECT id,wav FROM calls WHERE id IN ({marks}) AND NOT {HELD}", *part)  # someone may have starred one meanwhile
            part = [r["id"] for r in rows]
            if not part:
                continue
            marks = users.marks(part)
            db.execute(f"DELETE FROM calls WHERE id IN ({marks})" if log else f"UPDATE calls SET wav=NULL WHERE id IN ({marks})", part)
            if log:
                db.execute(f"DELETE FROM texts WHERE call_id IN ({marks})", part)
                gone["calls"] += len(part)
        for r in rows:
            if path := rec_path(r["wav"]):
                os.remove(path)
                drop_clean(r["wav"])
                gone["recordings"] += 1
    return gone


class Out:
    """A zip is written as it is sent, so it needs no room on the memory card. zipfile only needs these two calls."""

    def __init__(self, send):
        self.send = send

    def write(self, data):
        self.send(bytes(data))
        return len(data)

    def flush(self):
        pass


def package(send, f, role, n, safe):
    """Folders by channel and day, plus a spreadsheet. Files the cleanup removes meanwhile are left out."""
    w, args = choose(f, role)
    chans = {c["id"]: c["name"] for c in settings["channels"]}
    clean = lambda s: re.sub(r"[^A-Za-z0-9 _-]", "", s).strip()[:40]
    sheet = io.StringIO()
    table = csv.writer(sheet)
    table.writerow(["time", "seconds", "channel", "radio_id", "radio_name", "target_id", "target_name", "protocol", "emergency", "encrypted", "file", "transcript", "morse"])
    ids = [r["id"] for r in q(f"SELECT id FROM calls WHERE wav IS NOT NULL AND {w} ORDER BY start,id", *args)]
    done = 0
    with zipfile.ZipFile(Out(send), "w", zipfile.ZIP_STORED) as z:
        for i in ids:
            r = next(iter(q("SELECT *,(SELECT clear(text) FROM texts WHERE call_id=calls.id) AS text FROM calls WHERE id=?", i)), None)
            path = rec_path(r["wav"]) if r else None
            if not path:
                continue
            mdc = r["proto"] == "Analog"
            who, at = n["mdc" if mdc else "radio"].get(r["src"], ""), time.localtime(r["start"])
            to = n["radio" if r["to_radio"] else "tg"].get(r["tgt"], "")
            shown = who or (f"{r['src']:04X}" if mdc else str(r["src"])) if r["src"] else "No ID"
            chan = chans.get(r["chan"], f"Channel {r['chan']}")
            file = f"{clean(chan) or 'Channel'} {r['chan']}/{time.strftime('%Y-%m-%d', at)}/{time.strftime('%H%M%S', at)} {clean(shown)}" + \
                   (f" to {clean(to or str(r['tgt']))}" if r["tgt"] else "") + f" {i}.wav"
            try:
                z.writestr(zipfile.ZipInfo(file, max(tuple(at)[:6], (1980, 1, 1, 0, 0, 0))), sound(path))
            except (FileNotFoundError, Bad):
                continue
            done += 1
            table.writerow([time.strftime("%Y-%m-%d %H:%M:%S", at), (r["ms"] or 0) / 1000, safe(chan), shown if mdc and not who else r["src"] or "", safe(who), r["tgt"] or "", safe(to),
                            r["proto"], "yes" if r["emergency"] else "", "yes" if r["enc"] else "", file, safe(r["text"] or ""), safe(r["morse"] or "")])
        z.writestr("calls.csv", "\ufeff" + sheet.getvalue())
    return done


def drop(kind, ids, forever):
    """Take radios off the list and forget their names. Without forever, a radio comes back the next time it is heard."""
    if kind not in ("radio", "mdc"):
        raise Bad("Only radio IDs can be removed here.")
    until = 2 ** 53 if forever else int(time.time())
    with lock:
        for i in ids:
            db.execute(f"DELETE FROM {NAME_TYPES[kind]} WHERE type=? AND id=?", (kind, i))
            db.execute("INSERT OR REPLACE INTO dropped VALUES(?,?,?)", (kind, i, until))


def undrop(kind, ids):
    with lock:
        for i in ids:
            db.execute("DELETE FROM dropped WHERE type=? AND id=?", (kind, i))
