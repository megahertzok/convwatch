"""Who changed what. Every change made in the web page passes through one place, which compares before and after.

Secrets never get here: a key or password that changed is only ever "changed". Nobody can edit or clear this from the page.
"""
import copy, hashlib, time

import alerts, mqtt, recaps
import core
from core import DEFAULTS, db, keys, names, q, settings

with db:
    db.executescript("""CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY, at INTEGER, user TEXT, place TEXT, ip TEXT, what TEXT);
CREATE INDEX IF NOT EXISTS audit_at ON audit(at);""")

LABELS = {"public_host": "public address", "department": "department name", "accent": "color", "color": "custom color", "tint": "background tint", "length": "recap length", "audio_days": "days to keep audio", "max_gb": "storage limit (GB)",
          "log_days": "days to keep the call log", "signal_days": "days to keep the signaling log", "auto_update": "nightly updates", "frequency_mhz": "frequency",
          "squelch_level": "squelch level (dB)", "nac": "NAC", "bp_key": "basic privacy key number", "tgs": "talkgroups", "perms": "permissions", "ppm": "PPM", "enc": "encryption rule", "text": "transcripts", "recap": "recaps", "budget": "monthly limit ($)", "extra": "added instructions", "codes": "radio codes", "encrypted": "include encrypted calls",
          "unknown": "flag unknown radios", "keywords": "keywords", "speech_words": "words to expect", "short": "leave out names", "skip": "leave radio IDs off the list", "quiet": "hours of silence", "clean": "noise cleanup", "named_tones": "only named tones", "tone_words": "words after tones", "days": "days", "from": "from hour", "to": "to hour", "chans": "channels", "on": "turned on"}
HIDDEN = {"next_channel", "scan_ok"}


def show(v):
    if v is None:
        return "all"
    if v is True or v is False:
        return "yes" if v else "no"
    if isinstance(v, (list, tuple)):
        return ", ".join(map(str, v)) or "none"
    return str(v) if v != "" else "blank"


def write(user, place, ip, what):
    q("INSERT INTO audit(at,user,place,ip,what) VALUES(?,?,?,?,?)", int(time.time()), user, place, ip, what[:1000])


def snap(people):
    """Everything a change can touch, without the secrets themselves."""
    mark = lambda *x: hashlib.sha256("|".join(map(str, x)).encode()).hexdigest()
    secret = lambda p: {f for f, _, hide, _ in alerts.KINDS[p["kind"]][1] if hide}
    role = lambda u: people.role(u)["name"]
    s = copy.deepcopy(settings)
    chan = {c["id"]: c["name"] for c in s["channels"]}
    watch = {}
    for cid, w in s["watch"].items():
        if cid.isdigit() and int(cid) in chan:
            for tg, r in [("", w)] + list(w.get("tgs", {}).items()):
                watch[cid, tg] = {"name": chan[int(cid)] + (f" talkgroup {tg}" if tg else ""), **{k: v for k, v in r.items() if k != "tgs"}}
    claude = {k: mark(v) if k == "key" else v for k, v in recaps.conf.items() if k != "since"}
    return {
        "Claude recaps": {0: {"name": "settings", **claude}},
        "MQTT": {0: {"name": "settings", **{k: mark(v) if k == "password" else v for k, v in mqtt.conf.items()}}},
        "Setting": {k: s[k] for k in DEFAULTS if k not in ("channels", "receivers", "watch") and k not in HIDDEN},
        "Channel": {c["id"]: c for c in s["channels"]}, "Receiver": {r["id"]: {"name": str(r["id"]), **r} for r in s["receivers"]}, "Watch rules for": watch,
        "User": {u["id"]: {"name": u["name"], "role": role(u), "turned off": u["off"], "password": mark(u["hash"])} for u in people.users},
        "Role": {r["id"]: {k: r[k] for k in ("name", "perms", "channels", "tgs", "keys")} for r in people.all_roles()},
        "Key": {k: {"name": f"{v['label'] or 'without a name'} ({k})", "type": v.get("type", ""), "key": v["key"] and mark(v["key"])} for k, v in keys.items()},
        "Alert destination": {p["id"]: {k: mark(v) if k in secret(p) | {"refresh"} else v for k, v in p.items() if k not in ("id", "renewed")} for p in alerts.places},
    }


HASHED = {"password", "key", "refresh", "url", "token", "secret", "topic", "user"}


def compare(a, b):
    out = []
    for kind in a:
        if kind == "Setting":
            out += [f"Set {LABELS.get(k, k.replace('_', ' '))} to {show(v)} (was {show(a[kind][k])})" for k, v in b[kind].items() if a[kind][k] != v]
            continue
        rules = kind == "Watch rules for"
        for i in dict.fromkeys([*a[kind], *b[kind]]):
            old, new = a[kind].get(i), b[kind].get(i)
            if old == new:
                continue
            if new is None:
                out.append(f"Removed {kind[0].lower() + kind[1:]} {old['name']}")
            elif old is None and not rules:
                extra = f", role {new['role']}" if kind == "User" else ""
                out.append(f"Added {kind[0].lower() + kind[1:]} {new['name']}{extra}")
            else:
                old = old or {}
                bits = []
                for k in dict.fromkeys([*new, *old]):
                    x, y = old.get(k), new.get(k)
                    if kind == "Key" and k == "key" and not (x and y):
                        continue  # locked, unlocked or entered again, which has its own line
                    if x == y or rules and k == "name" or k == "id" or rules and k not in old and not y:
                        continue
                    n = LABELS.get(k, k.replace("_", " "))
                    bits.append(f"{n} changed" if k in HASHED and kind in ("User", "Key", "Alert destination", "Claude recaps") else f"{n} {show(y)}" + (f" (was {show(x)})" if k in old else ""))
                if bits:
                    out.append(f"{kind} {new['name']}: " + "; ".join(bits))
    return out


ADMIN = {"check": "Checked for updates", "update": "Started an update", "rollback": "Started going back to the version before the last update", "tunnel-forget": "Removed the saved tunnel token", "rtl-driver": "Repaired the RTL-SDR driver", "serial-setup": "Set up the GPIO serial port", "reboot": "Restarted the server"}


def told(path, b, people):
    """Actions that do not show up as a changed setting. Worked out before they happen, while the old names still exist."""
    who = lambda uid: (people.get(str(uid)) or {"name": "someone"})["name"]
    count = lambda n, w: f"{n} {w}{'' if n == 1 else 's'}"
    call = lambda i: next((time.strftime("%b %-d %H:%M:%S", time.localtime(r["start"])) for r in q("SELECT start FROM calls WHERE id=?", i)), "?") if str(i).isdigit() else "?"
    inc = lambda i: next((r["name"] for r in q("SELECT name FROM incidents WHERE id=?", i)), "?") if str(i).isdigit() else "?"
    if path == "name":
        t, i, n = b.get("type"), str(b.get("id")), str(b.get("name", "")).strip()[:60]
        kind = {"radio": "radio", "tg": "talkgroup", "status": "status", "mdc": "MDC radio", "tones": "tones"}.get(t, "?")
        old = names().get(t, {}).get(int(i)) if i.isdigit() else None
        return None if (old or "") == n else f"Named {kind} {i} {n}" + (f" (was {old})" if old else "") if n else f"Removed the name of {kind} {i}" + (f" ({old})" if old else "")
    return {
        "names/import": lambda: "Imported names from a file", "alarm/clear": lambda: "Cleared the emergency alarms",
        "keep": lambda: f"{'Kept' if b.get('on') else 'Stopped keeping'} {count(len(b.get('ids') or []), 'recording')} forever",
        "radios/remove": lambda: ("Put back " if b.get("back") else "Removed ") + count(len(b.get("ids") or []), "radio ID") + (" for good" if b.get("forever") else ""),
        "calls/delete": lambda: f"Deleted the call from {call(b.get('id'))}", "restart": lambda: "Restarted the decoders",
        "codes/new": lambda: f"Made an access code for {who(b.get('user'))}", "codes/cancel": lambda: f"Cancelled the access code of {who(b.get('user'))}",
        "passkeys/link": lambda: f"Made a passkey link for {who(b.get('user')) if b.get('user') else 'themselves'}",
        "passkeys/remove": lambda: "Removed a passkey", "users/signout": lambda: f"Signed out {who(b.get('id'))} everywhere",
        "logo": lambda: "Changed the logo" if b.get("image") else "Removed the logo", "admin": lambda: ADMIN.get(b.get("action")),
        "tunnel": lambda: "Turned on remote access" if b.get("on") else "Turned off remote access", "dongles/serial": lambda: f"Wrote serial number {b.get('serial')} to a dongle",
        "tones": lambda: f"Saved tone pair {b.get('a')}" + (f" then {b.get('b')}" if b.get("b") else "") + f" Hz, name {str(b.get('name') or '').strip()[:60] or 'blank'}, alerts to " + ("the usual destinations" if b.get("to") is None else ", ".join(p["name"] for p in alerts.places if p["id"] in b["to"]) or "nobody"),
        "tones/remove": lambda: f"Removed the name and alerts of tone pair {alerts.tone_of(b['key'])} Hz",
        "alerts/test": lambda: "Sent a test alert", "helper/pair": lambda: "Made a pairing code for a transcript helper",
        "helper/forget": lambda: "Disconnected the transcript helper", "helper/set": lambda: "Changed what happens when the transcript helper is offline", "keys/unlock": lambda: "Unlocked the encryption keys", "keys/lock": lambda: "Locked the encryption keys" if core.ring.mode == "locked" else "Cleared the encryption keys from memory", "keys/reset": lambda: "Threw away the locked encryption keys",
        "keys/mode": lambda: "Encryption keys: " + ("new passphrase" if core.ring.mode == b.get("mode") == "locked" else {"open": "kept as a file on this computer", "locked": "locked with a passphrase", "memory": "kept in memory only"}.get(b.get("mode"), "")),
        "transcribe/skip": lambda: "Cleared the transcript queue", "transcribe/earlier": lambda: f"Asked for transcripts of the last {count(int(b.get('hours')), 'hour')}", "claude/test": lambda: "Tested Claude recaps", "roast": lambda: "Asked Claude to comment on the report card", "recap": lambda: "Asked Claude for a recap" + (f" of incident {inc(b.get('incident'))}" if b.get("incident") else f" of {count(len(b.get('ids') or []), 'call')}"), "transcribe": lambda: f"Asked for {count(len(b.get('ids') or []), 'transcript')}",
        "backup": lambda: "Downloaded a backup, with keys and users", "backup/restore": lambda: "Restored a backup: " + ", ".join(map(str, b.get("parts") or [])),
        "incidents/save": lambda: f"Changed incident {inc(b.get('id'))}" if b.get("id") else f"Started incident {str(b.get('name', '')).strip()[:80]}",
        "incidents/remove": lambda: f"Deleted incident {inc(b.get('id'))}", "incidents/drop": lambda: "Removed an entry from an incident",
        "incidents/add": lambda: f"Added calls to incident {inc(b.get('id'))}" if b.get("id") else f"Started incident {str(b.get('name', '')).strip()[:80]} with {count(len(b.get('ids') or []), 'call')}", "incidents/note": lambda: f"Added a note to incident {inc(b.get('id'))}",
    }.get(path, lambda: None)()


def rows(find="", before=None, limit=200):
    like = "%" + find.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
    return q("SELECT * FROM audit WHERE (?='' OR what LIKE ? ESCAPE '!' OR user LIKE ? ESCAPE '!') AND id<? ORDER BY id DESC LIMIT ?", find, like, like, before or 2 ** 62, limit)
