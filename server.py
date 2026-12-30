#!/usr/bin/env python3
"""ConvWatch web server: monitors conventional P25, DMR and analog channels, logs calls, serves the web GUI.

Two listeners: HTTPS on the local network (username and password), and plain HTTP on loopback for a Cloudflare tunnel
(passkeys and one-time codes only, with no access to keys, users or system tasks). Keys, settings, recordings and the call
log live in the data directory, never in the source tree. See radio.py for receiving, users.py for who may do what.
"""
import base64, collections, csv, hashlib, io, json, os, re, resource, secrets, shutil, signal, socket, ssl, sys, tempfile, threading, time, wave
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit
import queue

import alerts, attention, audit, backup, bulk, core, hardware, health, incidents, mmdvm, mqtt, noise, offload, passkeys, radio, recaps, reports, signaling, transcribe, users, vault
from core import (NAME_TYPES, REC, Bad, P, add_key, audio, clean_channel, clean_path, clean_receiver, clean_settings, db, drop_clean, import_keys, key_list, keys, live,
                  lock, log, names, number, plain_audio, q, read_json, rec_path, save_keys, settings, store_settings, write_private)

APP = os.path.dirname(os.path.abspath(__file__))
PORT = int(os.environ.get("CONVWATCH_PORT", "8443"))
PUBLIC_PORT = int(os.environ.get("CONVWATCH_PUBLIC_PORT", "8090"))
CERT = os.environ.get("CONVWATCH_CERT", "/etc/convwatch/cert.pem")
CERTKEY = os.environ.get("CONVWATCH_CERTKEY", "/etc/convwatch/key.pem")
ADMIN = os.environ.get("CONVWATCH_ADMIN", "/var/lib/convwatch-admin")
ADMIN_ACTIONS = ("check", "update", "rollback", "tunnel-forget", "rtl-driver", "serial-setup", "reboot", "tunnel-on", "tunnel-off")


# ---------------------------------------------------------------- recordings and storage
def recordings():
    for e in os.scandir(REC):
        if e.is_dir():
            yield from (x for x in os.scandir(e.path) if x.is_file())
        elif e.is_file():
            yield e


def remove_wav(name):
    p = rec_path(name)
    if p:
        os.remove(p)
        drop_clean(name)


def clean_size(name):
    try:
        return os.path.getsize(clean_path(name))
    except OSError:
        return 0


tidy = threading.Event()


def cleanup_loop():
    while True:
        try:
            now = int(time.time())
            if settings["audio_days"]:
                for r in q("SELECT id,wav FROM calls WHERE wav IS NOT NULL AND NOT keep AND NOT " + incidents.HELD + " AND start<?",
                           now - settings["audio_days"] * 86400):
                    remove_wav(r["wav"])
                    q("UPDATE calls SET wav=NULL WHERE id=?", r["id"])
            if settings["log_days"]:
                q("DELETE FROM calls WHERE wav IS NULL AND NOT keep AND NOT " + incidents.HELD + " AND start<?", now - settings["log_days"] * 86400)
            for e in recordings():  # left half-written by a power loss
                if e.name.startswith("TEMP_") and e.stat().st_mtime < now - 86400:
                    os.remove(e.path)
            q("DELETE FROM frames WHERE last<?", now - settings["signal_days"] * 86400)
            q("DELETE FROM frames WHERE id<=(SELECT MAX(id) FROM frames)-200000")
            q("DELETE FROM texts WHERE call_id NOT IN (SELECT id FROM calls)")
            q("DELETE FROM places WHERE call_id IS NULL AND at<?", now - 86400)
            keep = {r["wav"] for r in q("SELECT wav FROM calls WHERE (keep OR " + incidents.HELD + ") AND wav IS NOT NULL")}
            q("DELETE FROM audit WHERE at<?", now - 730 * 86400)
            if settings["log_days"]:
                q("DELETE FROM recaps WHERE end<?", now - settings["log_days"] * 86400)
            files = sorted((e.stat().st_mtime, e.stat().st_size, os.path.relpath(e.path, REC)) for e in recordings()
                           if e.name.endswith(".wav") and not e.name.startswith("TEMP_"))
            files = [(at, size + clean_size(name), name) for at, size, name in files]
            total, limit = sum(f[1] for f in files), settings["max_gb"] * 1e9
            free = shutil.disk_usage(REC).free
            for _, size, name in files:
                if total <= limit and free > 1e9:
                    break
                if name in keep:
                    continue
                remove_wav(name)
                q("UPDATE calls SET wav=NULL WHERE wav=?", name)
                total, free = total - size, free + size
        except OSError as e:
            log("cleanup:", e)
        tidy.wait(600)
        tidy.clear()


# ---------------------------------------------------------------- sessions
SESSION = 30 * 86400
people = users.Users()
codes = users.Codes(people)
pk = passkeys.Store(core.DATA, write_private)
token_hash = lambda token: hashlib.sha256(token.encode()).hexdigest()


def load_sessions():
    """hash of token -> {exp, user, proof, public}. Kept on disk so a restart signs nobody out."""
    out, owner = {}, people.owner()
    for t, x in read_json(P("sessions.json"), {}).items():
        if isinstance(x, list):  # from before there were users
            x = {"exp": x[0], "user": owner, "proof": ("pk:" if x[2] else "pw:") + str(x[1]), "public": x[2]}
        out[t] = x
    return out


sessions = load_sessions()


def session_user(token, public):
    """A session dies with the user, password or passkey that made it, and never crosses listeners."""
    s = sessions.get(token_hash(token))
    if not s or s["exp"] < time.time() or s["public"] != public:
        return None
    u = people.get(s["user"])
    if not u or u["off"]:
        return None
    kind, _, proof = s["proof"].partition(":")
    if kind == "pw" and proof != u["stamp"] or \
            kind == "pk" and not any(p["id"] == proof and p.get("user") == u["id"] for p in pk.all()) or \
            kind == "code" and people.role(u).get("admin"):
        return None
    return u


def save_sessions():
    write_private(P("sessions.json"), json.dumps(sessions))


def new_session(user, proof, public, length=SESSION):
    token = secrets.token_urlsafe(32)
    with lock:
        for t in [t for t, x in sessions.items() if x["exp"] < time.time()]:
            del sessions[t]
        sessions[token_hash(token)] = {"exp": time.time() + length, "user": user["id"], "proof": proof, "public": public}
        save_sessions()
    return ("Set-Cookie", f"convwatch={token}; Path=/; Max-Age={length}; Secure; HttpOnly; SameSite=Strict")


def end_sessions(uid):
    with lock:
        for t in [t for t, x in sessions.items() if x["user"] == uid]:
            del sessions[t]
        save_sessions()


def admin_info():
    """What the root helper last did. It alone writes these files; this process can only ask."""
    try:
        info = read_json(os.path.join(ADMIN, "status.json"), {})
    except ValueError:
        info = {}
    try:
        info["requested"] = open(P("admin.request")).read().strip()
    except OSError:
        info["requested"] = ""
    info["helper"] = os.path.isdir(ADMIN)
    try:  # the version "Go back" leads to: release, commit and when the backup was made
        with open(os.path.join(ADMIN, "rollback")) as f:
            info["back"] = dict(zip(("release", "version", "saved"), f.read().split("\n")))
    except OSError:
        info["back"] = None
    if info.get("state") == "running" or info["requested"]:
        try:
            p = read_json(os.path.join(ADMIN, "progress.json"), None)
        except ValueError:
            p = None
        if p and not p["done"] and p["time"] > time.time() - 60:
            info["progress"] = p
    return info


def read_log(most=200_000):
    try:
        with open(os.path.join(ADMIN, "log.txt"), errors="replace") as f:
            return f.read()[-most:]
    except OSError:
        return ""


def task_history():
    out = []
    try:
        files = [n for n in os.listdir(os.path.join(ADMIN, "logs")) if re.fullmatch(r"\d{1,12}\.json", n)]
    except OSError:
        files = []
    for n in sorted(files, key=lambda n: int(n[:-5]), reverse=True)[:30]:
        try:
            d = read_json(os.path.join(ADMIN, "logs", n), {})
        except (OSError, ValueError):
            continue
        out.append({"id": n[:-5], "at": os.path.getmtime(os.path.join(ADMIN, "logs", n)), **{k: d.get(k) for k in ("action", "state", "began", "ended", "before", "after", "message")}})
    # The update that first brought this in was run by the version before, which did not file its log. It is still in log.txt.
    now, path = admin_info(), os.path.join(ADMIN, "log.txt")
    try:
        at = os.path.getmtime(path) if os.path.getsize(path) else 0
    except OSError:
        at = 0
    if at > max([0, *(x.pop("at") for x in out)]) and now.get("state") in ("done", "failed") and now.get("action") != "booted":
        out.insert(0, {"id": "0", "action": now.get("action"), "state": now["state"], "began": int(at), "ended": None, "before": None, "after": None, "message": now.get("message", "")})
    return out


def ask_admin(action):
    if action not in ADMIN_ACTIONS:
        raise Bad("Unknown action.")
    i = admin_info()
    if not i["helper"]:
        raise Bad("The system helper is not installed. Run install.sh on the server.")
    if i["requested"] or i.get("state") == "running":
        raise Bad("Another system task is still running. Wait for it to finish.")
    write_private(P("admin.request"), action + "\n")


# ---------------------------------------------------------------- web
CALL_COLS = "id,start,end,src,tgt,kind,emergency,enc,alg,kid,nac,cc,slot,tone,proto,freq,talker,detail,wav IS NOT NULL AS has_audio,ms," \
            "to_radio,sig,status,times,lat,lon,chan,flags,keep,morse,clean=1 AS cleaned,sealed,(SELECT clear(text) FROM texts WHERE call_id=calls.id) AS text"
# A finished call that nothing could be made of: encrypted without its key, or no ID and no audio. "ms" stays set after audio expires.
LOCKED = "Some of these recordings are locked. Unlock the encryption keys first."
UNDECODED = "(kind NOT IN ('signal','data','control') AND ms IS NULL AND (enc OR (NOT src AND NOT tgt)))"


def call_filter(a, role):
    base, args = users.visible(role)
    where = [base]
    g = lambda k: a.get(k, [""])[0].strip()
    if g("radio"):
        t = g("radio")
        mdc = int(t, 16) if re.fullmatch(r"[0-9A-Fa-f]{4}", t) else -1
        if t.isdigit():
            where.append("((proto!='Analog' AND src=?) OR (to_radio AND tgt=?) OR (proto='Analog' AND src=?))")
            args += [int(t), int(t), mdc]
        else:
            where.append("((proto!='Analog' AND src IN (SELECT id FROM names WHERE type='radio' AND name LIKE ?)) OR "
                         "(proto='Analog' AND (src=? OR src IN (SELECT id FROM names2 WHERE type='mdc' AND name LIKE ?))))")
            args += [f"%{t}%", mdc, f"%{t}%"]
    if g("tg").isdigit():
        where.append("tgt=? AND NOT to_radio")
        args.append(int(g("tg")))
    if g("chan").isdigit():
        where.append("chan=?")
        args.append(int(g("chan")))
    extra = {"signal": "kind='signal'", "location": "lat IS NOT NULL", "analog": "kind='analog'", "emergency": "emergency=1",
             "encrypted": "enc=1", "clear": "enc=0", "audio": "wav IS NOT NULL", "nokey": UNDECODED, "private": "kind='private'",
             "kept": "keep=1", "flagged": "flags!=''", "text": "id IN (SELECT call_id FROM texts WHERE text!='')", "morse": "morse!=''" if users.may(role, "recordings") else "0", "group": "kind='group'", "data": "kind IN ('data','control')"}.get(g("type"))
    where.append(extra or "1=1")
    if extra != UNDECODED:
        where.append("NOT " + UNDECODED)
    if g("say"):  # every word has to be in there, in any order
        words = g("say").split()[:8] if users.may(role, "recordings") else []
        each = lambda column: " AND ".join([column + " LIKE ? ESCAPE '!'"] * len(words))
        where.append(f"(id IN (SELECT call_id FROM texts WHERE {each('clear(text)' if core.ring.vault_id else 'text')}) OR {each('morse')})" if words else "0")
        args += ["%" + re.sub(r"([!%_])", r"!\1", x) + "%" for x in words] * 2
    if g("before").isdigit():
        where.append("id<?")
        args.append(int(g("before")))
    return " AND ".join(where), args


SORTS = {"newest": "id DESC", "talkgroup": "to_radio, tgt, id DESC", "radio": "src, id DESC", "longest": "ms DESC, id DESC"}


def image_type(data):
    return "image/png" if data[:8] == b"\x89PNG\r\n\x1a\n" else "image/jpeg" if data[:3] == b"\xff\xd8\xff" else \
        "image/webp" if data[:4] == b"RIFF" and data[8:12] == b"WEBP" else None


def logo():
    try:
        with open(P("logo"), "rb") as f:
            return f.read()
    except FileNotFoundError:
        return b""


def look():
    """Appearance only: this is shown before sign-in."""
    try:
        stamp = int(os.stat(P("logo")).st_mtime)
    except FileNotFoundError:
        stamp = 0
    return {k: settings[k] for k in ("department", "accent", "color", "tint", "theme")} | {"logo": stamp}



def release_notes(path):
    out = []
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for line in f.read(200_000).splitlines():
                if m := re.fullmatch(r"## (\S+)(?: \((.*?)\))?", line.strip()):
                    out.append({"version": m[1], "date": m[2] or "", "items": []})
                elif line.startswith("- ") and out:
                    out[-1]["items"].append(line[2:].strip())
    except OSError:
        pass
    return out


def without_places(rows, role):
    """Blank what a role may not see: positions, and what was said."""
    if not users.may(role, "recordings"):
        for r in rows:
            r.pop("text", None)
            r.pop("morse", None)
    if not users.may(role, "locations"):
        for r in rows:
            r["lat"] = r["lon"] = None
    return rows


def shown_names(role):
    """Someone limited to a few talkgroups does not get to read the names of the rest."""
    n = names()
    if not users.limited(role) and (role.get("admin") or role["channels"] is None):
        return n
    w, args = users.visible(role)
    heard = {r["src"] for r in q(f"SELECT DISTINCT src FROM calls WHERE {w}", *args)}
    tgs = set(role["tgs"]) if role["tgs"] is not None else {r["tgt"] for r in q(f"SELECT DISTINCT tgt FROM calls WHERE NOT to_radio AND {w}", *args)}
    for t in ("radio", "mdc"):
        n[t] = {k: v for k, v in n[t].items() if k in heard}
    n["tg"] = {k: v for k, v in n["tg"].items() if k in tgs}
    return n


def shown_state(role):
    """Live state as one person may see it. A call they may not hear is only shown as the channel being busy."""
    chans = {}
    with lock:
        for c in settings["channels"]:
            if not role.get("admin") and role["channels"] is not None and c["id"] not in role["channels"]:
                continue
            s = dict(radio.status.get(c["id"]) or {"decoder": "off", "message": "", "calls": []})
            s["calls"] = [x if users.call_ok(role, c["id"], x) else {"hidden": True, "ms": x["ms"]} for x in s["calls"]]
            r = next((r for r in settings["receivers"] if r["id"] == c["receiver"]), None)
            if r and r["source"] == "mmdvm" and c["enabled"]:
                s["modem"], s["modem_text"] = radio.modem_state["ok"], radio.modem_state["text"]
            chans[c["id"]] = s
        return {"paused": radio.held(), "channels": chans, "tuners": {k: dict(v) for k, v in radio.tuners.items()},
                "alarms": [a for a in radio.alarms if a["chan"] in chans and (role.get("admin") or role["tgs"] is None or a["tgt"] in role["tgs"])]}


def shown_settings(role):
    if role.get("admin"):
        return settings
    keep = ("id", "name", "frequency_mhz", "mode", "enabled", "paused", "receiver")
    return {**{k: settings[k] for k in ("department", "accent", "color", "tint", "theme")},
            "channels": [{k: c[k] for k in keep} for c in settings["channels"] if role["channels"] is None or c["id"] in role["channels"]]}


def shown_keys(role):
    if role.get("admin"):
        return key_list()
    return [{"kid": k, "label": v["label"]} for k, v in sorted(keys.items()) if role["keys"] is None or k in role["keys"]]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60
    server_version, sys_version = "convwatch", ""
    user = role = None
    code = 200
    BIG = {"/api/backup/read": 2 ** 24, "/api/backup/restore": 2 ** 24}  # everything else has to be small

    def log_message(self, *a):
        pass

    def reply(self, body, ctype="application/json", code=200, headers=()):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
        self.code = code
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.common()
        for k, v in headers:
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def common(self):
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")  # map tiles need an origin
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                         "script-src 'self'; img-src 'self' data: https://tile.openstreetmap.org; media-src 'self' blob:; frame-ancestors 'none'")

    def token(self):
        c = SimpleCookie(self.headers.get("Cookie", "")).get("convwatch")
        return c.value if c else ""

    def who(self):
        """Looked up on every request, so a changed role or a removed user counts at once."""
        self.user = session_user(self.token(), self.server.public)
        self.role = people.role(self.user) if self.user else None
        return self.user

    def note(self, what, who=None):
        audit.write(who or self.user["name"], "remote" if self.server.public else "local", self.ip(), what)

    def ip(self):
        # Only cloudflared can reach the public listener, and Cloudflare sets this header itself.
        return (self.headers.get("CF-Connecting-IP") if self.server.public else None) or self.client_address[0]

    def wrong_site(self):
        if self.server.public and self.headers.get("Host", "").lower() != settings["public_host"]:
            self.close_connection = True
            self.reply({"error": "Not found."}, code=404)
            return True

    STATIC = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript"),
              "/app.css": ("app.css", "text/css"), "/look.js": ("look.js", "text/javascript"),
              "/settings.js": ("settings.js", "text/javascript"), "/playback.js": ("playback.js", "text/javascript"), "/extras.js": ("extras.js", "text/javascript"), "/help.js": ("help.js", "text/javascript"), "/bulk.js": ("bulk.js", "text/javascript"), "/incidents.js": ("incidents.js", "text/javascript"), "/leaflet.js": ("leaflet/leaflet.js", "text/javascript"),
              "/new.css": ("new.css", "text/css"), **{f"/fonts/roboto-{w}.woff2": (f"fonts/roboto-{w}.woff2", "font/woff2") for w in (300, 400, 500)},
              "/leaflet.css": ("leaflet/leaflet.css", "text/css"), "/convwatch-keys-sample.csv": ("keys-sample.csv", "text/csv")}
    # path: (what the role needs, method). None is anyone signed in; "admin" is the Administrator role.
    GET = {"/api/init": (None, "init"), "/api/calls": (None, "calls"), "/api/stats": (None, "stats"), "/api/radios": (None, "radios"),
           "/api/talkgroups": (None, "talkgroups"), "/api/live": (None, "events"), "/api/calls.csv": ("export", "export"),
           "/api/noise": ("admin", "noise_state"), "/api/names.csv": ("names", "names_csv"), "/api/locations": ("locations", "locations"), "/api/timeline": ("recordings", "timeline"), "/api/conversation": ("recordings", "conversation"), "/api/words": ("recordings", "words"), "/api/report": (None, "report"), "/api/next": ("recordings", "next_call"), "/api/recaps": ("recordings", "recap_list"), "/api/computer": ("admin", "computer"), "/api/transcribe/earlier": ("admin", "earlier_count"), "/api/transcripts": ("recordings", "transcript_status"),
           "/api/incidents": ("incidents", "incident_list"), "/api/incident": ("incidents", "incident"), "/api/incident.zip": ("incidents", "incident_zip"),
           "/api/audit": ("admin", "audit_rows"), "/api/audit.csv": ("admin", "audit_csv"), "/api/listen": ("live", "listen"),
           "/api/signals": ("expert", "signals"), "/api/signals/dmr": ("expert", "signal_sources"), "/api/signals.csv": ("expert", "signals_csv"), "/api/log": ("admin", "decoder_log"), "/api/notes": ("admin", "notes"),
           "/api/admin": ("admin", "admin_state"), "/api/tasks": ("admin", "task_logs"), "/api/tones": ("admin", "tones"), "/api/hardware": ("admin", "hardware"),
           "/api/recordings": ("recordings", "bulk_count"), "/api/recordings.zip": ("recordings", "bulk_zip")}
    POST = {"/api/logout": (None, "logout"), "/api/password": (None, "password"), "/api/look": (None, "my_look"), "/api/passkeys/self": (None, "passkey_self"),
            "/api/passkeys/remove": (None, "passkey_remove"), "/api/name": ("names", "save_name"), "/api/names/import": ("names", "import_names"),
            "/api/alarm/clear": ("alarms", "clear_alarm"), "/api/keep": ("keep", "keep"),
            "/api/incidents/save": ("incidents", "incident_save"), "/api/incidents/add": ("incidents", "incident_add"), "/api/incidents/note": ("incidents", "incident_note"),
            "/api/incidents/drop": ("incidents", "incident_drop"), "/api/incidents/remove": ("incidents", "incident_remove"),
            "/api/transcribe/retry": ("admin", "transcribe_retry"), "/api/transcribe/skip": ("admin", "transcribe_skip"), "/api/transcribe/earlier": ("admin", "earlier_add"),
            "/api/helper/pair": ("admin", "helper_pair"), "/api/helper/set": ("admin", "helper_set"), "/api/helper/forget": ("admin", "helper_forget"),
            "/api/mqtt": ("admin", "mqtt_save"), "/api/roast": ("recaps", "roast"), "/api/claude": ("admin", "claude_save"), "/api/claude/forget": ("admin", "claude_forget"), "/api/claude/test": ("admin", "claude_test"), "/api/recap": ("recaps", "recap"),
            "/api/backup": ("admin", "backup_make"), "/api/backup/read": ("admin", "backup_read"), "/api/backup/restore": ("admin", "backup_restore"), "/api/transcribe": ("admin", "transcribe"),
            "/api/watch": ("admin", "save_watch"), "/api/tones": ("admin", "tone_save"), "/api/tones/remove": ("admin", "tone_remove"), "/api/alerts": ("admin", "alert_save"), "/api/alerts/remove": ("admin", "alert_remove"), "/api/alerts/test": ("admin", "alert_test"),
            "/api/alerts/signin": ("admin", "alert_signin"), "/api/alerts/finish": ("admin", "alert_finish"), "/api/alerts/telegram": ("admin", "alert_telegram"),
            "/api/settings": ("admin", "save_settings"), "/api/plan": ("admin", "plan"),
            "/api/channels": ("admin", "save_channel"), "/api/channels/remove": ("admin", "remove_channel"), "/api/channels/pause": ("admin", "pause_channel"),
            "/api/receivers": ("admin", "save_receiver"), "/api/receivers/remove": ("admin", "remove_receiver"),
            "/api/radios/remove": ("names", "radios_remove"), "/api/recordings/delete": ("admin", "bulk_delete"),
            "/api/calls/delete": ("admin", "delete_call"), "/api/restart": ("admin", "restart"), "/api/logo": ("admin", "save_logo"),
            "/api/codes/new": ("admin", "code_new"), "/api/codes/cancel": ("admin", "code_cancel"),
            "/api/keys/add": ("admin", "key_add"), "/api/keys/remove": ("admin", "key_remove"), "/api/keys/import": ("admin", "keys_import"), "/api/keys/unlock": ("admin", "keys_unlock"), "/api/keys/lock": ("admin", "keys_lock"), "/api/keys/mode": ("admin", "keys_mode"), "/api/keys/reset": ("admin", "keys_reset"), "/api/admin": ("admin", "admin"),
            "/api/probe": ("admin", "probe"), "/api/dongles": ("admin", "dongles"), "/api/dongles/serial": ("admin", "dongle_serial"),
            "/api/dongles/finish": ("admin", "dongles_finish"), "/api/tunnel": ("admin", "tunnel"), "/api/passkeys/link": ("admin", "passkey_link"),
            "/api/users": ("admin", "user_save"), "/api/users/remove": ("admin", "user_remove"), "/api/users/signout": ("admin", "user_signout"),
            "/api/roles": ("admin", "role_save"), "/api/roles/remove": ("admin", "role_remove")}

    def allowed(self, need):
        if need is None or (self.role.get("admin") if need == "admin" else users.may(self.role, need)):
            return True
        self.reply({"error": "Your role does not allow that. Ask the administrator."}, code=403)
        return False

    def do_GET(self):
        if self.wrong_site():
            return
        u = urlsplit(self.path)
        a = parse_qs(u.query, keep_blank_values=True)
        try:
            if u.path in self.STATIC:
                name, ctype = self.STATIC[u.path]
                return self.reply(open(os.path.join(APP, "web", name), "rb").read(), ctype)
            if u.path == "/api/health" and not self.server.public and self.client_address[0] == "127.0.0.1":
                return self.health()
            if u.path == "/api/signin":
                return self.reply({"public": self.server.public, "look": look()})
            if u.path == "/logo":
                data = logo()
                return self.reply(data or b"", image_type(data) or "text/plain", 200 if data else 404)
            if not self.who():
                return self.reply({"error": "Sign in first."}, code=401)
            if u.path.startswith("/api/audio/"):
                return self.allowed("recordings") and self.wav(u.path.rsplit("/", 1)[1], "download" in a, "clean" in a)
            need, name = self.GET.get(u.path, (None, None))
            if not name:
                return self.reply({"error": "Not found."}, code=404)
            if self.allowed(need):
                getattr(self, name)(a)
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError, TimeoutError):
            self.close_connection = True

    def do_POST(self):
        if self.wrong_site():
            return
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if size > (self.BIG.get(self.path, 2 ** 20) if self.path not in self.BIG or self.who() and self.role.get("admin") else 0) or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                self.close_connection = True
                return self.reply({"error": "Bad request."}, code=400)
            body = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            self.close_connection = True
            return self.reply({"error": "Bad request."}, code=400)
        try:
            if self.path in ("/api/helper/job", "/api/helper/done"):
                return self.helper_call(body)
            if self.server.public and self.path.startswith("/api/passkey/"):
                return self.passkey(self.path[13:], body)
            if self.path == "/api/code" and self.server.public:
                user = codes.use(body.get("code", ""), self.ip())
                self.note("Signed in with an access code", user["name"])
                return self.reply({"ok": True}, headers=[new_session(user, "code:", True, users.CODE_SESSION)])
            if self.path == "/api/login" and not self.server.public:
                try:
                    user = people.sign_in(body.get("username", ""), body.get("password", ""), self.ip())
                except Bad:
                    known = people.named(body.get("username", ""))  # an unknown name may be a password typed into the wrong box
                    if alerts.once(("sign-in", self.ip(), bool(known) and known["id"]), 60):
                        self.note("Wrong password, sign-in refused", known["name"] if known else "unknown user")
                    raise
                self.note("Signed in with a password", user["name"])
                return self.reply({"ok": True}, headers=[new_session(user, "pw:" + user["stamp"], False)])
            if not self.who():
                return self.reply({"error": "Sign in first."}, code=401)
            need, name = self.POST.get(self.path, (None, None))
            if not name:
                return self.reply({"error": "Not found."}, code=404)
            if not self.allowed(need):
                return
            path, who, self.code = self.path[5:], self.user["name"], 200
            before, words = audit.snap(people), audit.told(path, body, people)
            getattr(self, name)(body)
            if self.code < 300:
                people.load()
                lines = audit.compare(before, audit.snap(people))
                for line in ([words] if words else []) + lines:
                    self.note(line, who)
        except (Bad, passkeys.Refused) as e:
            self.reply({"error": str(e)}, code=400)
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError, TimeoutError):
            self.close_connection = True

    # ---- the helper that makes transcripts on another computer
    def helper_call(self, b):
        """Signed with the helper's own secret, not a session. Never through the public address."""
        if self.server.public or not offload.check(self.headers.get("Authorization")):
            return self.reply({"error": "Not found." if self.server.public else "This pairing code no longer works."}, code=404 if self.server.public else 403)
        offload.heard(b.get("name"))
        if self.path.endswith("done"):
            transcribe.done(b)
            return self.reply({"ok": True})
        transcribe.hand_over()
        self.reply({"job": transcribe.job()})

    def helper_pair(self, _):
        token = offload.pair()
        with open(CERT, encoding="ascii") as f:
            cert = re.search(r"-----BEGIN CERTIFICATE-----.*?-----END CERTIFICATE-----", f.read(), re.S)[0]
        hosts = [] if self.server.public else [self.headers.get("Host", "").rsplit(":", 1)[0]]
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(("10.255.255.255", 9))  # nothing is sent, this only picks the address this computer uses
                hosts.append(s.getsockname()[0])
        except OSError:
            pass
        hosts.append(socket.gethostname().split(".")[0] + ".local")
        urls = list(dict.fromkeys(f"https://{h}:{PORT}" for h in hosts if re.fullmatch(r"[\w.-]+", h) and h not in ("localhost", "127.0.0.1")))
        code = {"u": urls or [f"https://127.0.0.1:{PORT}"], "f": hashlib.sha256(ssl.PEM_cert_to_DER_cert(cert)).hexdigest(), "t": token}
        self.reply({"code": "cw1." + base64.urlsafe_b64encode(json.dumps(code).encode()).decode()})

    def helper_set(self, b):
        offload.set_fallback(b.get("fallback"))
        transcribe.again()
        self.reply(offload.shown())

    def helper_forget(self, _):
        offload.forget()
        transcribe.again()
        self.reply(offload.shown())

    # ---- reading
    def health(self):
        cs = [{"name": c["name"], **{k: (radio.status.get(c["id"]) or {}).get(k) for k in ("decoder", "message")}}
              for c in settings["channels"] if radio.active(c)]
        self.reply({"channels": cs, "modem": radio.modem_state["text"],
                    "tuners": [{"error": t["error"], "lap_ms": t["lap_ms"], "stops": len(t["stops"])} for t in radio.tuners.values()]})

    def init(self, _):
        me, boss = self.user, bool(self.role.get("admin"))
        mine = [p for p in pk.all() if boss or p.get("user") == me["id"]]
        d = {"settings": shown_settings(self.role), "keys": shown_keys(self.role), "look": look(), "names": shown_names(self.role),
             "state": shown_state(self.role), "public": self.server.public, "locked": core.ring.locked,
             "me": {"id": me["id"], "name": me["name"], "role": self.role["name"], "admin": boss, "perms": self.role["perms"],
                    "limited": users.limited(self.role), "password": bool(me["hash"]), "style": me.get("style", "classic"), "recaps": recaps.conf["on"], "code": sessions[token_hash(self.token())]["proof"] == "code:"},
             "passkeys": [{k: p.get(k) for k in ("id", "user", "name", "added", "used")} for p in mine]}
        if boss:
            d.update(keyring=core.keys_state(), tones={"pl": core.PL_TONES, "dpl": core.DPL_CODES}, admin=admin_info(), roles=people.all_roles(), perms=users.PERMS, codes=codes.active(),
                     users=[{**{k: u.get(k) for k in ("id", "name", "role", "off", "added", "seen", "how")}, "password": bool(u["hash"])}
                            for u in people.users],
                     alerts=alerts.shown(), alert_kinds={k: [v[0], [[f, t, hide] for f, t, hide, _ in v[1]]] for k, v in alerts.KINDS.items()}, alert_events=alerts.EVENTS,
                     speech=transcribe.info(), noise=noise.info(), claude=recaps.shown(), mqtt=mqtt.shown(), helper=offload.shown(), needs=attention.shown(), backup=read_json(P("backup.json"), {}).get("made"), plan=radio.describe(settings["channels"], settings["receivers"]))
        self.reply(d)

    def calls(self, a):
        w, args = call_filter(a, self.role)
        order = SORTS.get(a.get("sort", [""])[0], SORTS["newest"])
        skip = a.get("offset", ["0"])[0]
        self.reply(without_places(q(f"SELECT {CALL_COLS} FROM calls WHERE {w} ORDER BY {order} LIMIT 100 OFFSET ?",
                                    *args, int(skip) if skip.isdigit() and len(skip) < 10 else 0), self.role))

    def timeline(self, a):
        """Recorded transmissions in the order they happened."""
        lo, hi = (a.get(k, ["0"])[0] for k in ("from", "to"))
        w, args = call_filter({k: v for k, v in a.items() if k in ("radio", "tg", "chan", "say")}, self.role)
        rows = q(f"""SELECT id,start,ms,src,tgt,kind,to_radio,emergency,enc,kid,proto,slot,tone,talker,chan,flags,keep,morse,clean=1 AS cleaned,sealed,
            (SELECT clear(text) FROM texts WHERE call_id=calls.id) AS text FROM calls WHERE wav IS NOT NULL
            AND start>=? AND start<? AND {w} ORDER BY start DESC,id DESC LIMIT 3000""",
                 int(lo) if lo.isdigit() else 0, int(hi) if hi.isdigit() and int(hi) else 2 ** 40, *args)
        self.reply(rows[::-1])

    def words(self, a):
        """What was said in one call, word by word with times, for following along."""
        w, args = users.visible(self.role)
        i = a.get("id", [""])[0]
        r = q(f"SELECT clear(words) AS words FROM texts WHERE call_id=(SELECT id FROM calls WHERE id=? AND {w})", int(i), *args) if i.isdigit() and len(i) < 16 else []
        self.reply(json.loads(r[0]["words"]) if r and r[0]["words"] else [])

    def report(self, a):
        lo, hi = (a.get(k, ["0"])[0] for k in ("from", "to"))
        lo, hi = (int(x) if x.isdigit() and len(x) < 12 else 0 for x in (lo, hi))
        if not lo < hi <= lo + 400 * 86400:
            return self.reply({"error": "Choose a start before the end, at most a year apart."}, code=400)
        w, args = users.visible(self.role)
        self.reply(reports.summary(lo, hi, w, args, UNDECODED, shown_names(self.role)))

    def next_call(self, a):
        """The recording that followed this one: same channel and talkgroup, the same two radios, or the same analog channel."""
        i = a.get("id", [""])[0]
        w, args = users.visible(self.role)
        c = next(iter(q(f"SELECT * FROM calls WHERE id=? AND {w}", int(i), *args)), None) if i.isdigit() and len(i) < 16 else None
        if not c:
            return self.reply({"call": None})
        if c["to_radio"]:
            same, more = "to_radio AND ((src=? AND tgt=?) OR (src=? AND tgt=?))", [c["src"], c["tgt"], c["tgt"], c["src"]]
        elif c["proto"] == "Analog":
            same, more = "proto='Analog'", []
        else:
            same, more = "NOT to_radio AND proto!='Analog' AND tgt IS ?", [c["tgt"]]
        r = q(f"SELECT {CALL_COLS} FROM calls WHERE wav IS NOT NULL AND chan=? AND {same} AND (start>? OR start=? AND id>?) AND {w} ORDER BY start,id LIMIT 1",
              c["chan"], *more, c["start"], c["start"], c["id"], *args)
        self.reply({"call": without_places(r, self.role)[0] if r else None})

    def computer(self, a):
        h = a.get("hours", [""])[0]
        self.reply(health.shown(int(h) if h in ("1", "24", "168", "720", "2160") else 24, sum(e.stat().st_size for e in recordings())))

    def transcript_status(self, _):
        self.reply(transcribe.status(self.role))

    def recap_list(self, a):
        lo, hi = (int(x) if (x := a.get(k, ["0"])[0]).isdigit() and len(x) < 12 else 0 for k in ("from", "to"))
        self.reply(recaps.listing(self.role, lo, hi or 2 ** 40))

    # ---- incidents
    def incident_list(self, _):
        self.reply(incidents.listing())

    def incident(self, a):
        try:
            self.reply(incidents.detail(a.get("id", [""])[0], self.role))
        except Bad as e:
            self.reply({"error": str(e)}, code=404)

    def incident_zip(self, a):
        if not self.allowed("recordings"):
            return
        with core.scratch() as f:
            try:
                name = incidents.package(f, a.get("id", [""])[0], self.role, self.safe)
            except Bad as e:
                return self.reply({"error": str(e)}, code=404)
            self.note(f"Exported incident {name}")
            size = f.seek(0, 2)
            f.seek(0)
            self.send_response(200)
            for k, v in (("Content-Type", "application/zip"), ("Content-Length", str(size)), ("Content-Disposition", f'attachment; filename="{name}.zip"')):
                self.send_header(k, v)
            self.common()
            self.end_headers()
            shutil.copyfileobj(f, self.wfile)

    # ---- audit log
    def audit_rows(self, a):
        g = lambda k: a.get(k, [""])[0].strip()
        self.reply(audit.rows(g("find")[:100], int(g("before")) if g("before").isdigit() and len(g("before")) < 16 else None))

    def audit_csv(self, a):
        out = io.StringIO()
        c = csv.writer(out)
        c.writerow(["time", "user", "from", "address", "what"])
        for r in audit.rows(limit=10 ** 6):
            c.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["at"])), self.safe(r["user"]), r["place"], r["ip"], self.safe(r["what"])])
        self.note("Exported the audit log")
        self.reply(out.getvalue().encode(), "text/csv", headers=[("Content-Disposition", 'attachment; filename="convwatch-audit.csv"')])

    MOST = 500  # transmissions in one download

    def conversation(self, a):
        """Several recordings as one file, in the order they happened, with a short pause between them."""
        ids = [int(x) for x in a.get("ids", [""])[0].split(",") if x.isdigit() and len(x) < 16]
        if not ids or len(ids) > self.MOST:
            return self.reply({"error": f"Choose 1 to {self.MOST} transmissions."}, code=400)
        w, args = users.visible(self.role)
        rows = q(f"SELECT wav,start,tgt,to_radio,sealed FROM calls WHERE wav IS NOT NULL AND id IN ({users.marks(ids)}) AND {w} ORDER BY start,id", *ids, *args)
        if core.ring.locked and any(r["sealed"] for r in rows):
            return self.reply({"error": LOCKED}, code=423)
        with core.scratch() as f:
            with wave.open(f, "wb") as out:
                out.setnchannels(1)
                out.setsampwidth(2)
                out.setframerate(8000)
                first = True
                for r in rows:
                    path = rec_path(r["wav"])
                    if path and "clean" in a and os.path.isfile(clean_path(r["wav"])):
                        path = clean_path(r["wav"])
                    pcm = plain_audio(path) if path else b""
                    if pcm:
                        out.writeframes(pcm if first else bytes(6400) + pcm)
                        first = False
            if first:
                return self.reply({"error": "Those recordings are gone."}, code=404)
            n = shown_names(self.role)["tg"]
            groups = {r["tgt"] for r in rows if not r["to_radio"]}
            what = n.get(groups.pop(), "Conversation") if len(groups) == 1 else "Conversation"
            name = re.sub(r"[^A-Za-z0-9 _-]", "", what).strip() + time.strftime(" %Y-%m-%d %H%M", time.localtime(rows[0]["start"])) + ".wav"
            self.note(f"Downloaded {len(rows)} recordings as one file: {name[:-4]}")
            size = f.seek(0, 2)
            f.seek(0)
            self.send_response(200)
            for k, v in (("Content-Type", "audio/wav"), ("Content-Length", str(size)), ("Content-Disposition", f'attachment; filename="{name}"')):
                self.send_header(k, v)
            self.common()
            self.end_headers()
            shutil.copyfileobj(f, self.wfile)

    # ---- many recordings at once
    def bulk_count(self, a):
        try:
            self.reply(bulk.count({k: v[0] for k, v in a.items()}, self.role))
        except Bad as e:
            self.reply({"error": str(e)}, code=400)

    def bulk_zip(self, a):
        """Sent in chunks while it is made. If something breaks, the browser sees a failed download, not a short file."""
        f = {k: v[0] for k, v in a.items()}
        try:
            w, args = bulk.choose(f, self.role)
        except Bad as e:
            return self.reply({"error": str(e)}, code=400)
        if not q(f"SELECT 1 FROM calls WHERE wav IS NOT NULL AND {w} LIMIT 1", *args):
            return self.reply({"error": "There are no recordings to download."}, code=404)
        if core.ring.locked and q(f"SELECT 1 FROM calls WHERE wav IS NOT NULL AND sealed AND {w} LIMIT 1", *args):
            return self.reply({"error": LOCKED + " Or choose only clear calls."}, code=423)
        self.send_response(200)
        for k, v in (("Content-Type", "application/zip"), ("Transfer-Encoding", "chunked"),
                     ("Content-Disposition", time.strftime('attachment; filename="ConvWatch recordings %Y-%m-%d %H%M.zip"'))):
            self.send_header(k, v)
        self.common()
        self.end_headers()
        self.close_connection = True

        def send(data):
            if data:
                self.wfile.write(b"%x\r\n" % len(data) + data + b"\r\n")
        n = bulk.package(send, f, self.role, shown_names(self.role), self.safe)
        self.wfile.write(b"0\r\n\r\n")
        self.note(f"Downloaded {n} recordings as a zip")

    def bulk_delete(self, b):
        gone = bulk.delete(b.get("filter") or {}, self.role, bool(b.get("log")))
        self.note(f"Deleted {gone['recordings']} recordings" + (f" and {gone['calls']} calls from the log" if b.get("log") else ""))
        live.send({"t": "calls"})
        self.reply(gone)

    def radios_remove(self, b):
        ids = sorted({int(i) for i in (b.get("ids") or [])[:20000] if str(i).isdigit() and 0 < int(i) <= 0xFFFFFF})
        if not ids:
            raise Bad("Choose a radio first.")
        if b.get("back"):
            bulk.undrop(b.get("type"), ids)
        else:
            bulk.drop(b.get("type"), ids, bool(b.get("forever")))
        self.reply({"ok": True})

    def radios(self, a):
        if a.get("show", [""])[0] == "removed":
            n = shown_names(self.role)
            if users.limited(self.role) or self.role["channels"] is not None:
                return self.reply([])
            return self.reply([{"type": r["type"], "id": r["id"], "forever": r["until"] >= 2 ** 52, "calls": r["calls"], "ms": r["ms"], "first": r["first"], "last": r["last"], "talker": r["talker"] or ""}
                               for r in q("""SELECT d.*, COUNT(c.id) AS calls, COALESCE(SUM(c.ms),0) AS ms, MIN(c.start) AS first, MAX(c.start) AS last, MAX(c.talker) AS talker FROM dropped d
                               LEFT JOIN calls c ON c.src=d.id AND (c.proto='Analog')=(d.type='mdc') AND c.kind!='signal' GROUP BY d.type,d.id HAVING last IS NULL OR last<=d.until ORDER BY d.id""")
                               if r["id"] not in n[r["type"]]])
        self.reply(self.ids("radio", "src", "AND proto!='Analog'") + self.ids("mdc", "src", "AND proto='Analog'"))

    def talkgroups(self, _):
        self.reply(self.ids("tg", "tgt", "AND NOT to_radio"))

    def ids(self, kind, col, more):
        """Everyone heard, plus IDs that were named before they were heard."""
        w, args = users.visible(self.role)
        named = f"UNION SELECT id FROM {NAME_TYPES[kind]} WHERE type='{kind}'" if not users.limited(self.role) and self.role["channels"] is None else ""
        w = f"{col}>0 {more} AND NOT {UNDECODED} AND {w}"
        listed = w if kind == "tg" else f"""{w} AND (NOT {alerts.unlisted()} OR src IN (SELECT id FROM {NAME_TYPES[kind]} WHERE type='{kind}'))
            AND NOT EXISTS (SELECT 1 FROM dropped d WHERE d.type='{kind}' AND d.id=src AND start<=d.until)"""
        rows = q(f"""SELECT i.id, COALESCE(c.calls,0) AS calls, COALESCE(c.ms,0) AS ms, c.first, c.last,
            COALESCE(c.emergencies,0) AS emergencies, COALESCE(c.talker,'') AS talker, c.keys, c.radios
            FROM (SELECT {col} AS id FROM calls WHERE {listed} {named}) i
            LEFT JOIN (SELECT {col} AS id, SUM(kind!='signal') AS calls, SUM(ms) AS ms, MIN(start) AS first, MAX(start) AS last,
            SUM(emergency) AS emergencies, MAX(talker) AS talker, COUNT(DISTINCT src) AS radios,
            GROUP_CONCAT(DISTINCT CASE WHEN enc THEN COALESCE(kid,0) ELSE -1 END) AS keys FROM calls WHERE {w} GROUP BY {col}) c
            ON c.id=i.id GROUP BY i.id ORDER BY c.last IS NULL, c.last DESC, i.id""", *args, *args)
        return [{**r, "type": kind} for r in rows]

    def locations(self, a):
        hours = a.get("hours", ["24"])[0]
        since = time.time() - (int(hours) if hours.isdigit() and len(hours) < 6 else 24) * 3600
        w, args = call_filter({"radio": a.get("radio", [""])}, self.role)
        cols = CALL_COLS.replace("lat,lon,", "")
        rows = q(f"""SELECT * FROM (
            SELECT {cols},lat,lon,start AS at,0 AS nth FROM calls WHERE lat IS NOT NULL AND start>=? AND {w} AND id NOT IN (SELECT call_id FROM places WHERE call_id IS NOT NULL)
            UNION ALL SELECT c.*,p.lat,p.lon,p.at,p.id FROM places p JOIN (SELECT {cols} FROM calls WHERE end>=? AND {w}) c ON c.id=p.call_id WHERE p.at>=?)
            ORDER BY at DESC, nth DESC, id DESC LIMIT 4000""", int(since), *args, int(since), *args, int(since))
        self.reply(without_places([{**r, "start": r["at"]} for r in rows], self.role))

    def signal_rows(self, a, limit):
        g = lambda k: a.get(k, [""])[0].strip()
        where, args = ["1=1"], []
        if self.role["channels"] is not None:
            where.append(f"chan IN ({users.marks(self.role['channels'])})")
            args += self.role["channels"]
        kinds = {"signaling": "sig NOT IN ('trunked','preamble','voice','crypto') AND kind!='PDU'", "unknown": "sig='other'", "crypto": "sig='crypto'",
                 "data": "kind='PDU' OR sig IN ('location','data')", "affiliation": "sig IN ('affiliation','registration')", "damaged": "NOT crc",
                 "voice": "kind='LC' AND sig='voice'", "talk_permit": "sig='talk_permit'", "dvrs": "sig IN ('dvrs_register','dvrs_grant')", "dmr": "kind IN ('CSBK','DMR')"}
        if g("show") in kinds:
            where.append(f"({kinds[g('show')]})")
        if g("chan").isdigit():
            where.append("chan=?")
            args.append(int(g("chan")))
        if g("radio").isdigit():
            where.append("(src=? OR (to_radio AND tgt=?))")
            args += [int(g("radio")), int(g("radio"))]
        if g("before").isdigit():
            where.append("id<?")
            args.append(int(g("before")))
        rows = q(f"SELECT * FROM frames WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?", *args, limit)
        for r in rows:
            r["title"] = signaling.label(r)
            if r["sig"] in signaling.OBSERVED:
                r["confidence"], r["basis"] = signaling.OBSERVED[r["sig"]]["confidence"], signaling.OBSERVED[r["sig"]]["basis"]
            r["maker"] = (signaling.DMR_MAKERS if r["kind"] == "CSBK" else signaling.MAKERS).get(r["mfid"], "") if r["mfid"] else ""
        return rows

    def signal_sources(self, _):
        """Per DMR channel: whether control blocks reach this computer at all, so an empty log can be told from a deaf one."""
        out = []
        for c in settings["channels"]:
            if not core.hears(c, "dmr") or self.role["channels"] is not None and c["id"] not in self.role["channels"]:
                continue
            r = q("""SELECT COALESCE(SUM(times),0) AS n, MAX(last) AS last, COALESCE(SUM(CASE WHEN sig IN ('trunked','preamble','wake') THEN times END),0) AS routine
                FROM frames WHERE chan=? AND kind='CSBK'""", c["id"])[0]
            out.append({"chan": c["id"], **r, "calls": q("SELECT COUNT(*) AS n FROM calls WHERE chan=? AND proto='DMR' AND kind!='signal'", c["id"])[0]["n"]})
        self.reply(out)

    def signals(self, a):
        self.reply(self.signal_rows(a, 100))

    def signals_csv(self, a):
        n, out = shown_names(self.role), io.StringIO()
        c = csv.writer(out)
        c.writerow(["time", "times", "channel", "kind", "message", "confidence", "radio_id", "radio_name", "target_id", "target_is_radio",
                    "opcode", "maker", "nac", "crc_ok", "raw_hex", "call_id"])
        for r in self.signal_rows(a, 200000):
            c.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["at"])), r["times"], r["chan"], r["kind"], self.safe(r["title"]),
                        r.get("confidence", ""), r["src"] or "", self.safe(n["mdc" if r["kind"] == "MDC" else "radio"].get(r["src"], "")), r["tgt"] or "",
                        r["to_radio"], "" if r["op"] is None else f"{r['op']:02X}", "" if r["mfid"] is None else f"{r['mfid']:02X}",
                        "" if r["nac"] is None else f"{r['nac']:03X}", r["crc"], r["raw"], r["call_id"] or ""])
        self.reply(out.getvalue().encode(), "text/csv", headers=[("Content-Disposition", "attachment; filename=signaling.csv")])

    def decoder_log(self, a):
        chan = a.get("chan", [""])[0]
        c = radio.running.get(int(chan)) if chan.isdigit() else next(iter(radio.running.values()), None)
        self.reply({"lines": list(c.log)[-200:] if c else []})

    def notes(self, _):
        """Release notes: what is installed, plus anything newer the last check found on GitHub."""
        have = release_notes(os.path.join(APP, "CHANGELOG.md"))
        mine = {n["version"] for n in have}
        ahead = [{**n, "available": True} for n in release_notes(os.path.join(ADMIN, "changelog.md")) if n["version"] not in mine]
        self.reply({"notes": ahead + have, "version": have[0]["version"] if have else ""})

    def admin_state(self, _):
        self.reply({**admin_info(), "log": read_log(6000)})

    def task_logs(self, a):
        """What the root helper did lately. The list without the text, or the text of one."""
        want = a.get("id", [""])[0]
        if want:
            if not re.fullmatch(r"\d{1,12}", want):
                raise Bad("That log is gone.")
            if want == "0":
                return self.reply({"text": read_log()})
            try:
                return self.reply({"text": read_json(os.path.join(ADMIN, "logs", want + ".json"), {}).get("text", "")})
            except ValueError:
                raise Bad("That log cannot be read.")
        self.reply(task_history())

    def tones(self, _):
        self.reply({"pairs": alerts.tone_list(), "on": [c["name"] for c in settings["channels"] if c["enabled"] and (core.hears(c, "analog") or core.hears(c, "p25"))]})

    def hardware(self, _):
        self.reply(hardware.passive())

    def names_csv(self, _):
        n = shown_names(self.role)
        out = io.StringIO()
        csv.writer(out).writerows([["type", "id", "name"]] + [[t, i, v] for t in sorted(n) for i, v in sorted(n[t].items())])
        self.reply(out.getvalue().encode(), "text/csv", headers=[("Content-Disposition", "attachment; filename=convwatch-names.csv")])

    def stats(self, _):
        w, args = users.visible(self.role)
        w += " AND NOT " + UNDECODED
        day = time.localtime()
        midnight = int(time.mktime((day.tm_year, day.tm_mon, day.tm_mday, 0, 0, 0, 0, 0, -1)))
        r = q(f"""SELECT COALESCE(SUM(kind!='signal'),0) AS calls, COALESCE(SUM(ms),0) AS ms, COUNT(DISTINCT NULLIF(src,0)) AS radios,
              COALESCE(SUM(emergency),0) AS emergencies FROM calls WHERE start>=? AND {w}""", midnight, *args)[0]
        now = int(time.time()) // 3600 * 3600
        hours = {x["h"]: x["n"] for x in q(f"SELECT start/3600*3600 AS h, COUNT(*) AS n FROM calls WHERE kind!='signal' AND start>=? AND {w} GROUP BY h",
                                           now - 23 * 3600, *args)}
        r["hours"] = [[h, hours.get(h, 0)] for h in range(now - 23 * 3600, now + 1, 3600)]
        if self.role.get("admin"):
            r["kept"] = sum(os.path.getsize(p) for x in q("SELECT wav FROM calls WHERE keep AND wav IS NOT NULL") if (p := rec_path(x["wav"])))
            r["muted"] = q(f"SELECT COUNT(*) AS n FROM calls WHERE start>=? AND {UNDECODED}", midnight)[0]["n"]
            r.update(used=sum(e.stat().st_size for e in recordings()), free=shutil.disk_usage(REC).free)
        self.reply(r)

    @staticmethod
    def safe(s):  # spreadsheets run these as formulas
        return "'" + s if s and s[0] in "=+-@\t\r" else s

    def export(self, a):
        self.note("Exported the call log")
        w, args = call_filter(a, self.role)
        n, out, safe = shown_names(self.role), io.StringIO(), self.safe
        chans = {c["id"]: c["name"] for c in settings["channels"]}
        c = csv.writer(out)
        c.writerow(["start", "seconds", "radio_id", "radio_name", "target_id", "target_name", "type", "emergency",
                    "encrypted", "algorithm", "key_id", "key_name", "nac", "color_code", "slot", "tone", "protocol",
                    "frequency_mhz", "recording", "detail", "status", "latitude", "longitude", "channel", "flags", "kept", "transcript", "morse"])
        for r in without_places(q(f"SELECT *,(SELECT clear(text) FROM texts WHERE call_id=calls.id) AS text FROM calls WHERE {w} ORDER BY id DESC", *args), self.role):
            mdc = r["proto"] == "Analog"
            who = n["radio"] if r["to_radio"] else n["tg"]
            c.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["start"])),
                        "" if r["ms"] is None else r["ms"] / 1000, f"{r['src']:04X}" if mdc and r["src"] else r["src"],
                        safe(n["mdc" if mdc else "radio"].get(r["src"], "")), r["tgt"],
                        safe(who.get(r["tgt"], "")), r["kind"], r["emergency"], r["enc"],
                        "" if r["alg"] is None else f"{r['alg']:02X}", "" if r["kid"] is None else f"{r['kid']:04X}",
                        safe(keys.get(f"{r['kid'] or 0:04X}", {}).get("label", "") if r["enc"] else ""),
                        "" if r["nac"] is None else f"{r['nac']:03X}", r["cc"], r["slot"], r["tone"], r["proto"],
                        "" if not r["freq"] else r["freq"] / 1e6,
                        r["wav"] or "", safe(r["detail"] or ""), r["status"], r["lat"], r["lon"], safe(chans.get(r["chan"], "")), r["flags"], r["keep"], safe(r.get("text") or ""), safe(r.get("morse") or "")])
        self.reply(out.getvalue().encode(), "text/csv", headers=[("Content-Disposition", "attachment; filename=calls.csv")])

    def wav(self, cid, download, clean=False):
        w, args = users.visible(self.role)
        r = q(f"SELECT wav,src,tgt,to_radio,start,proto FROM calls WHERE id=? AND {w}", int(cid), *args) if cid.isdigit() and len(cid) < 16 else []
        path = rec_path(r[0]["wav"]) if r else None
        if not path:
            return self.reply({"error": "No recording for that call."}, code=404)
        if clean and os.path.isfile(clean_path(r[0]["wav"])):
            path = clean_path(r[0]["wav"])
        try:
            data = core.sound(path)
        except core.Locked as e:
            return self.reply({"error": str(e)}, code=423)
        h = [("Accept-Ranges", "bytes")]
        if download:
            self.note("Downloaded a recording: " + self.file_name(r[0])[:-4])
            h.append(("Content-Disposition", f'attachment; filename="{self.file_name(r[0])}"'))
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if m and (m[1] or m[2]):  # Safari will not play audio without range support
            size = len(data)
            lo = int(m[1]) if m[1] else max(0, size - int(m[2]))
            hi = min(int(m[2]), size - 1) if m[1] and m[2] else size - 1
            if lo > hi:
                return self.reply(b"", "audio/wav", 416, [("Content-Range", f"bytes */{size}")])
            return self.reply(data[lo:hi + 1], "audio/wav", 206, h + [("Content-Range", f"bytes {lo}-{hi}/{size}")])
        self.reply(data, "audio/wav", headers=h)

    def file_name(self, r):
        n = shown_names(self.role)
        who = n["mdc" if r["proto"] == "Analog" else "radio"].get(r["src"]) or (f"Radio {r['src']}" if r["src"] else "Call")
        to = (n["radio" if r["to_radio"] else "tg"].get(r["tgt"]) or str(r["tgt"])) if r["tgt"] else ""
        return re.sub(r"[^A-Za-z0-9 _-]", "", who + (" to " + to if to else "")).strip() + time.strftime(" %Y-%m-%d %H%M%S", time.localtime(r["start"])) + ".wav"

    # ---- live
    def follow(self, hub, ctype, first, make):
        """Send hub items for as long as the person stays signed in. make(item) returns bytes, or None to send nothing."""
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Connection", "close")
        self.common()
        self.end_headers()
        sub = hub.open()
        try:
            self.wfile.write(first)
            check = time.time() + 5
            quiet = time.time()
            while True:
                if time.time() > check:
                    if not self.who():
                        break
                    check = time.time() + 5
                try:
                    data = make(sub.get(timeout=0.25))
                except queue.Empty:
                    data = make(None)
                if not data and time.time() - quiet > 5:  # keeps dead connections from piling up
                    data = b": ping\n\n" if hub is live else b"\0\0\0\0"
                if data:
                    quiet = time.time()
                    self.wfile.write(data)
                    self.wfile.flush()
        finally:
            hub.close(sub)

    def events(self, _):
        event = lambda d: b"data: " + json.dumps(d).encode() + b"\n\n"
        last = [None]

        def make(item):
            if item is None:
                return None
            if item["t"] == "state":  # built per person, and only sent when it looks different to them
                d = event({"t": "state", "d": shown_state(self.role)})
                if d == last[0]:
                    return None
                last[0] = d
                return d
            return event(item)
        self.follow(live, "text/event-stream", event({"t": "state", "d": shown_state(self.role)}), make)

    DELAY = 0.8  # a limited listener hears audio this much later, so the call's talkgroup and key are known before any of it is sent

    def listen(self, a):
        only = {int(x) for x in a.get("chan", [""])[0].split(",") if x.isdigit()}
        held = collections.deque()
        frame = lambda i: bytes([i[0] & 255, i[1]]) + len(i[3]).to_bytes(2, "little") + i[3]

        def wanted(i):
            if only and i[0] not in only:
                return False
            return self.role.get("admin") or self.role["channels"] is None or i[0] in self.role["channels"]

        def heard(i):
            """Every call on that slot around this moment has to be allowed, and there has to be one."""
            c = radio.running.get(i[0])
            if not c:
                return False
            near, before = [], []
            for t, calls in list(c.timeline):
                if t <= i[2] - 0.3:
                    before = calls
                elif t <= i[2] + self.DELAY:
                    near += calls
            near = [x for x in before + near if not i[1] or not x["slot"] or x["slot"] == i[1]]
            return bool(near) and all(users.call_ok(self.role, i[0], x) for x in near)

        def make(item):
            if item and wanted(item):
                if not users.may(self.role, "live"):
                    return None
                if not users.limited(self.role):
                    return frame(item)
                held.append(item)
            out = b""
            while held and held[0][2] < time.time() - self.DELAY:
                i = held.popleft()
                if heard(i):
                    out += frame(i)
            return out or None
        self.follow(audio, "application/octet-stream", b"\0\0\0\0", make)

    # ---- signing in
    def passkey(self, step, b):
        host = settings["public_host"]
        if step == "options":
            token = b.get("token")
            owner = people.get(pk.link_ok(token) or "") if token else None
            if token and not owner:
                raise Bad("That link expired or was already used. Make a new one.")
            self.reply({"challenge": pk.challenge("new" if token else "confirm" if b.get("confirm") else "login"), "rp": host, "user": owner["name"] if owner else ""})
        elif step == "register":
            owner = people.get(pk.link_ok(b.get("token", "")) or "")
            pk.register(b, host)
            self.note("Added a passkey", owner["name"] if owner else "someone")
            self.reply({"ok": True})
        elif step == "login":
            p = pk.sign_in(b, host)
            u = people.get(p.get("user"))
            if not u or u["off"]:
                raise Bad("That account is turned off.")
            people.seen(u["id"], "passkey")
            self.note("Signed in with a passkey", u["name"])
            self.reply({"ok": True}, headers=[new_session(u, "pk:" + p["id"], True)])
        else:
            self.reply({"error": "Not found."}, code=404)

    def link_for(self, uid):
        if not settings["public_host"]:
            raise Bad("Set up the public address first. Passkeys belong to that address.")
        u = people.get(uid)
        if not u or u["off"]:
            raise Bad("Choose a user who is allowed to sign in.")
        return pk.make_link(settings["public_host"], uid)

    def passkey_link(self, b):
        self.reply({"link": self.link_for(str(b.get("user") or self.user["id"]))})

    def passkey_self(self, _):
        """Someone who signed in with a code saves a passkey on the device in their hand."""
        self.reply({"token": self.link_for(self.user["id"]).split("=", 1)[1]})

    def passkey_remove(self, b):
        p = next((p for p in pk.all() if p["id"] == b.get("id")), None)
        if p and (self.role.get("admin") or p.get("user") == self.user["id"]):
            pk.remove(p["id"])
        self.reply({"ok": True})

    def logout(self, _):
        with lock:
            sessions.pop(token_hash(self.token()), None)
            save_sessions()
        self.reply({"ok": True})

    def stay(self, u):
        """A new password ends every password session, so give this one a fresh start. Passkey sessions carry on as they are."""
        return [] if self.server.public else [new_session(u, "pw:" + u["stamp"], False)]

    def password(self, b):
        people.guard("password " + self.user["id"])
        if not self.user["hash"] or not users.password_ok(str(b.get("current", "")), self.user["hash"]):
            people.miss("password " + self.user["id"])
            raise Bad("Current password is wrong.")
        u = people.set_password(self.user["id"], b.get("new", ""))
        self.reply({"ok": True}, headers=self.stay(u))

    def my_look(self, b):
        people.set_style(self.user["id"], b.get("style"))
        self.reply({"ok": True})

    # ---- people
    def user_save(self, b):
        u = people.save_user(b)
        if u["off"]:
            codes.cancel(u["id"])
        mine = u["id"] == self.user["id"] and b.get("password")
        self.reply({"id": u["id"]}, headers=self.stay(u) if mine else [])

    def user_remove(self, b):
        uid = str(b.get("id"))
        if uid == self.user["id"]:
            raise Bad("You cannot remove yourself.")
        people.remove_user(uid)
        pk.drop_user(uid)
        codes.cancel(uid)
        end_sessions(uid)
        self.reply({"ok": True})

    def user_signout(self, b):
        end_sessions(str(b.get("id")))
        self.reply({"ok": True})

    def role_save(self, b):
        self.reply(people.save_role(b))

    def role_remove(self, b):
        people.remove_role(str(b.get("id")))
        self.reply({"ok": True})

    def code_new(self, b):
        if not settings["public_host"]:
            raise Bad("Codes are for the public address. Set up remote access first.")
        code = codes.make(str(b.get("user")), number(b.get("minutes", 15), 1, 10 ** 5, "Time", int))
        self.reply({"code": code, "url": "https://" + settings["public_host"]})

    def code_cancel(self, b):
        codes.cancel(str(b.get("user")))
        self.reply({"ok": True})

    # ---- channels and receivers
    @staticmethod
    def draft(b):
        """Settings as they would be with one channel or receiver added or changed."""
        cs, rs = [dict(c) for c in settings["channels"]], [dict(r) for r in settings["receivers"]]
        if b.get("channel"):
            c = clean_channel(b["channel"])
            old = next((i for i, x in enumerate(cs) if x["id"] == c["id"]), None) if c["id"] else None
            if old is None:
                c["id"] = settings["next_channel"]
                if len(cs) >= core.MAX_CHANNELS:
                    raise Bad(f"{core.MAX_CHANNELS} channels is the most ConvWatch handles.")
                cs.append(c)
            else:
                cs[old] = c
        if b.get("receiver"):
            r = clean_receiver(b["receiver"])
            old = next((i for i, x in enumerate(rs) if x["id"] == r["id"]), None) if r["id"] else None
            if old is None:
                r["id"] = max([x["id"] for x in rs], default=0) + 1
                if len(rs) >= core.MAX_RECEIVERS:
                    raise Bad(f"{core.MAX_RECEIVERS} receivers is the most ConvWatch handles.")
                rs.append(r)
            else:
                rs[old] = r
        return cs, rs

    def plan(self, b):
        cs, rs = self.draft(b)
        mark = radio.hop_mark(cs, rs)
        self.reply({"plan": radio.describe(cs, rs), "ask": bool(mark) and mark != settings["scan_ok"], "names": {c["id"]: c["name"] for c in cs}})

    def commit(self, cs, rs, accept):
        with lock:
            mark = radio.check(cs, rs, accept)
            store_settings({**settings, "channels": cs, "receivers": rs, "scan_ok": mark,
                            "next_channel": max([settings["next_channel"]] + [c["id"] + 1 for c in cs])})
        radio.apply()
        self.reply({"ok": True})

    def save_channel(self, b):
        self.commit(*self.draft({"channel": b.get("channel")}), bool(b.get("accept")))

    def save_receiver(self, b):
        self.commit(*self.draft({"receiver": b.get("receiver")}), bool(b.get("accept")))

    def pause_channel(self, b):
        """minutes: 0 resumes, -1 pauses until someone resumes it."""
        minutes = number(b.get("minutes"), -1, 10080, "Pause", int)
        until = minutes if minutes < 1 else int(time.time()) + minutes * 60
        with lock:
            cs = [dict(c) for c in settings["channels"]]
            c = next((c for c in cs if c["id"] == b.get("id")), None)
            if not c:
                raise Bad("That channel was removed.")
            c["paused"] = until
            store_settings({**settings, "channels": cs})
        radio.apply()
        live.send({"t": "settings"})
        self.reply({"ok": True})

    def remove_channel(self, b):
        self.commit([c for c in settings["channels"] if c["id"] != b.get("id")], settings["receivers"], True)

    def remove_receiver(self, b):
        if any(c["receiver"] == b.get("id") for c in settings["channels"]):
            raise Bad("A channel still uses that receiver. Move it to another one first.")
        if len(settings["receivers"]) < 2:
            raise Bad("ConvWatch needs one receiver.")
        self.commit(settings["channels"], [r for r in settings["receivers"] if r["id"] != b.get("id")], True)

    def save_settings(self, b):
        with lock:
            store_settings(clean_settings(b))
        radio.apply()
        tidy.set()
        if "speech_model" in b:
            transcribe.again()
        self.reply(settings)

    def tunnel(self, b):
        if not b.get("on"):
            ask_admin("tunnel-off")
            return self.reply({"ok": True})
        typed = str(b.get("token") or "").strip()
        m = re.search(r"eyJ[A-Za-z0-9_=-]{40,}", typed)
        if not m and (typed or not admin_info().get("tunnel_saved")):
            raise Bad("Paste the tunnel token from Cloudflare. It starts with eyJ. The whole install command works too.")
        with lock:
            new = clean_settings({"public_host": b.get("public_host", "")})
            if not new["public_host"]:
                raise Bad("Enter the public address you set in Cloudflare.")
            if m:
                write_private(P("tunnel.token"), m[0] + "\n")
            ask_admin("tunnel-on")
            store_settings(new)
        self.reply({"ok": True})

    def key_add(self, b):
        kid, changed = add_key(b.get("kid", ""), b.get("label", ""), b.get("type"), b.get("key", ""), b.get("replace"))
        if changed:
            radio.keys_changed()
        self.reply({"kid": kid})

    def keys_import(self, b):
        save = bool(b.get("save"))
        rows, fresh = core.import_ekc(b["ekc"], b.get("password", ""), save) if b.get("ekc") else import_keys(b.get("csv", ""), save)
        if b.get("save") and fresh:
            radio.keys_changed()
        self.reply({"rows": rows})

    def key_remove(self, b):
        with lock:
            core.unlocked()
            if keys.pop(str(b.get("kid")), None) is None:
                raise Bad("That key is already gone.")
            save_keys()
        radio.keys_changed()
        self.reply({"ok": True})

    def phrase_opens(self, phrase, use):
        """Try a passphrase, but not endlessly."""
        people.guard("keys")
        try:
            return use(str(phrase))
        except core.keyring.Wrong:
            people.miss("keys")
            raise Bad("That is not the passphrase of the keys.")

    def keys_moved(self):
        attention.tick()
        vault.wake.set()
        transcribe.wake.set()
        live.send({"t": "settings"})

    def keys_unlock(self, b):
        with lock:
            if not core.ring.locked:
                raise Bad("The keys are not locked.")
            self.phrase_opens(b.get("passphrase", ""), lambda p: core.ring.unlock(p, keys))
        self.keys_moved()
        radio.keys_changed()
        self.reply(core.keys_state())

    def keys_lock(self, _):
        with lock:
            if core.ring.mode == "open":
                raise Bad("Choose a passphrase first.")
            core.unlocked()
            core.ring.forget(keys)
        self.keys_moved()
        radio.keys_changed()
        self.reply(core.keys_state())

    def keys_mode(self, b):
        mode, phrase = b.get("mode"), str(b.get("passphrase", ""))
        if mode not in core.keyring.MODES:
            raise Bad("Choose how to keep the keys.")
        with lock:
            core.unlocked()
            if mode != "open" and len(phrase) < 12:
                raise Bad("Use a passphrase of at least 12 characters. A few random words work well.")
            if core.ring.strict:  # someone at an open page must not be able to take the lock off
                self.phrase_opens(b.get("current", ""), core.ring.test)
            was = core.ring.strict
            core.ring.change(mode, phrase, keys)
        self.keys_moved()
        if was != core.ring.strict:  # decoders write their recordings somewhere else now
            radio.keys_changed()
        self.reply(core.keys_state())

    def keys_reset(self, _):
        with lock:
            if not core.ring.locked:
                raise Bad("The keys are not locked.")
            vault.lose()
            core.ring.reset(keys)
        self.keys_moved()
        radio.keys_changed()
        self.reply(core.keys_state())

    def save_name(self, b):
        t = b.get("type")
        if t not in NAME_TYPES:
            raise Bad("Unknown name type.")
        top = {"mdc": 0xFFFF, "tones": 10 ** 11}.get(t, 0xFFFFFF)
        i, name = number(b.get("id"), 0 if t == "status" else 1, top, "ID", int), str(b.get("name", "")).strip()[:60]
        if not self.role.get("admin") and self.role["tgs"] is not None and t == "tg" and i not in self.role["tgs"]:
            raise Bad("Your role does not include that talkgroup.")
        if name:
            q(f"INSERT OR REPLACE INTO {NAME_TYPES[t]} VALUES(?,?,?)", t, i, name)
            bulk.undrop(t, [i])
        else:
            q(f"DELETE FROM {NAME_TYPES[t]} WHERE type=? AND id=?", t, i)
        if name:
            alerts.named(t, [i])
        self.reply({"ok": True})

    def delete_call(self, b):
        i = number(b.get("id"), 1, 2 ** 53, "Call", int)
        for r in q("SELECT wav FROM calls WHERE id=?", i):
            remove_wav(r["wav"])
        q("DELETE FROM calls WHERE id=?", i)
        q("DELETE FROM texts WHERE call_id=?", i)
        q("DELETE FROM incident_items WHERE call_id=?", i)
        self.reply({"ok": True})

    def keep(self, b):
        """Star calls, so no cleanup removes them, or take the star off again."""
        ids = [int(i) for i in (b.get("ids") or [])[:self.MOST] if str(i).isdigit()]
        w, args = users.visible(self.role)
        q(f"UPDATE calls SET keep=? WHERE id IN ({users.marks(ids)}) AND {w}", int(bool(b.get("on"))), *ids, *args)
        live.send({"t": "calls"})
        self.reply({"ok": True})

    def transcribe(self, b):
        ids = [int(i) for i in (b.get("ids") or [])[:self.MOST] if str(i).isdigit()]
        for r in q(f"SELECT id FROM calls WHERE id IN ({users.marks(ids)}) AND wav IS NOT NULL ORDER BY id", *ids):
            transcribe.add(r["id"], True)
        transcribe.again()
        self.reply(transcribe.info())

    def earlier_count(self, a):
        self.reply(transcribe.count_earlier(number(a.get("hours", [""])[0], 1, 87600, "The time to go back", int)))

    def earlier_add(self, b):
        self.reply({"calls": transcribe.add_earlier(number(b.get("hours"), 1, 87600, "The time to go back", int))})

    def transcribe_retry(self, _):
        transcribe.again()
        self.reply({"ok": True})

    def transcribe_skip(self, _):
        transcribe.skip()
        self.reply({"ok": True})

    def incident_save(self, b):
        self.reply({"id": incidents.save(b, self.user["name"])})

    def incident_add(self, b):
        self.reply(incidents.add(b, self.user["name"], self.role))
        tidy.set()

    def incident_note(self, b):
        incidents.note(b, self.user["name"])
        self.reply({"ok": True})

    def incident_drop(self, b):
        q("DELETE FROM incident_items WHERE id=?", number(b.get("item"), 1, 2 ** 53, "Entry", int))
        self.reply({"ok": True})

    def incident_remove(self, b):
        incidents.remove(b.get("id"))
        self.reply({"ok": True})

    # ---- recaps by Claude
    def recap(self, b):
        self.reply(recaps.by_hand(b, self.role, self.user["name"]))

    def mqtt_save(self, b):
        mqtt.save(b)
        self.reply(mqtt.shown())

    def roast(self, b):
        self.reply(recaps.roast(b, self.role))

    def claude_save(self, b):
        recaps.save(b)
        transcribe.again()
        self.reply(recaps.shown())

    def claude_forget(self, _):
        recaps.forget_key()
        self.reply(recaps.shown())

    def claude_test(self, _):
        self.reply(recaps.test())

    # ---- backup and restore
    def really(self, b):
        """A backup is the one way keys leave this computer, so an open page is not enough: prove again who is asking."""
        if self.server.public:
            p = pk.sign_in(b.get("passkey") or {}, settings["public_host"], "confirm")
            if p.get("user") != self.user["id"]:
                raise Bad("That passkey belongs to someone else.")
        else:
            people.guard("password " + self.user["id"])
            if not self.user["hash"] or not users.password_ok(str(b.get("password", "")), self.user["hash"]):
                people.miss("password " + self.user["id"])
                raise Bad("Your password is wrong.")

    def backup_make(self, b):
        if len(str(b.get("passphrase", ""))) >= 12:
            self.really(b)
        data = backup.make(b.get("passphrase", ""), admin_info().get("version", ""))
        write_private(P("backup.json"), json.dumps({"made": int(time.time())}))
        self.reply(data, "application/octet-stream")

    def backup_read(self, b):
        self.reply(backup.about(backup.read(b.get("file"), b.get("passphrase", ""))))

    def backup_restore(self, b):
        """Checked here, written by main() once everything else has stopped. systemd starts ConvWatch again."""
        global restore
        d = backup.read(b.get("file"), b.get("passphrase", ""))
        parts = backup.check(d, b.get("parts"))
        if "keys" in parts:
            vault.fits(d)
        restore = (d, parts)
        self.reply({"ok": True})
        threading.Timer(1, os.kill, (os.getpid(), signal.SIGTERM)).start()

    # ---- watching and alerts
    def save_watch(self, b):
        """Every channel of the page and the fields beside them, saved together or not at all."""
        rules = b.get("rules")
        if rules is None:  # one channel at a time, for scripts written before 1.17
            rules = {str(number(b.get("chan"), 1, 2 ** 31, "Channel", int)): b.get("rule") or {}}
        with lock:
            chans = {str(c["id"]) for c in settings["channels"]}
            more = clean_settings({k: b[k] for k in ("keywords", "speech_model", "speech_words") if k in b})
            store_settings({**more, "watch": {**{k: v for k, v in settings["watch"].items() if k in chans},
                                              **{k: alerts.clean_watch(r) for k, r in rules.items() if k in chans}}})
        transcribe.again()
        noise.again()
        self.reply(settings)

    def noise_state(self, _):
        self.reply(noise.info())

    def tone_save(self, b):
        self.reply({"key": alerts.save_tone(b)})

    def tone_remove(self, b):
        alerts.remove_tone(b.get("key"))
        self.reply({"ok": True})

    def alert_save(self, b):
        self.reply({"id": alerts.save_place(b)})

    def alert_remove(self, b):
        alerts.remove_place(b.get("id"))
        self.reply({"ok": True})

    def alert_test(self, b):
        alerts.test(b.get("id"))
        self.reply({"ok": True})

    def alert_signin(self, b):
        p = alerts.find(b.get("id"))
        try:
            self.reply(alerts.sign_in(p, bool(b.get("code", True))))
        except alerts.Failed as e:
            raise Bad("The sign-in could not start. " + str(e))

    def alert_finish(self, b):
        self.reply({"done": alerts.sign_in_check(alerts.find(b.get("id")), b.get("address", ""))})

    def alert_telegram(self, b):
        self.reply(alerts.telegram_chats(b.get("token"), b.get("id")))

    def admin(self, b):
        ask_admin(b.get("action"))
        self.reply({"ok": True})

    def dongles(self, b):
        """Labeling dongles: pause or resume, and say what is plugged in right now."""
        radio.hold(bool(b.get("on")))
        self.reply({"rtl": hardware.rtl_dongles()})

    def dongle_serial(self, b):
        radio.write_serial(str(b.get("serial", "")).strip())
        self.reply({"ok": True})

    def dongles_finish(self, b):
        """Point receivers at the labeled dongles: [{"serial": str, "receiver": id, 0 for a new one, or null for none}]."""
        plugged = [d["serial"] for d in hardware.rtl_dongles()]
        with lock:
            rs, uses = [dict(r) for r in settings["receivers"]], {}
            for x in b.get("dongles") or []:
                serial, rid = str(x.get("serial")), x.get("receiver")
                if plugged.count(serial) != 1:
                    raise Bad(f"{serial} is not plugged in, or two dongles have that serial number.")
                if rid is None:
                    continue
                if rid in uses:
                    raise Bad("Two dongles are set to the same receiver.")
                if rid == 0:
                    if len(rs) >= core.MAX_RECEIVERS:
                        raise Bad(f"{core.MAX_RECEIVERS} receivers is the most ConvWatch handles.")
                    rid = max([r["id"] for r in rs], default=0) + 1
                    rs.append(clean_receiver({"id": rid, "device": serial}))
                uses[rid] = serial
            if not uses:
                raise Bad("Choose a receiver for at least one dongle.")
            keep = []
            for r in rs:
                if r["source"] == "rtl" and r["id"] not in uses:
                    names_ = [c["name"] for c in settings["channels"] if c["receiver"] == r["id"]]
                    if names_:
                        raise Bad(f"The receiver for {', '.join(names_)} still needs a dongle.")
                    continue  # an unused receiver that points at an old number would only cause confusion
                keep.append(clean_receiver({**r, "device": uses.get(r["id"], r["device"])}))
            mark = radio.check(settings["channels"], keep, True)
            store_settings({**settings, "receivers": keep, "scan_ok": mark})
        radio.hold(False)
        radio.apply()
        self.reply({"ok": True})

    def probe(self, _):
        """Open the serial ports and ask for a modem. Skips the one already in use."""
        board = next((r for r in settings["receivers"] if r["source"] == "mmdvm"), None)
        busy = board["modem_port"] if board and radio.modem_state["ok"] else None
        found = []
        for p in mmdvm.ports():
            if busy and os.path.realpath(p) == os.path.realpath(busy):
                found.append({"port": busy, "baud": board["modem_baud"], "name": radio.modem_state["text"], "in_use": True})
            elif (hit := mmdvm.probe(p)):
                found.append(hit)
        self.reply(found)

    def import_names(self, b):
        """CSV rows of 'id,name', or 'type,id,name' as exported. Other lines are counted and skipped."""
        default = b.get("type") if b.get("type") in ("radio", "tg", "mdc") else "radio"
        good, skipped = [], 0
        for row in csv.reader(io.StringIO(str(b.get("csv", "")).lstrip("\ufeff"))):
            row = [c.strip() for c in row]
            kind = default
            if row and row[0].lower() in NAME_TYPES:
                kind, row = row[0].lower(), row[1:]
            if len(row) >= 2 and row[0].isdigit() and int(row[0]) <= (10 ** 11 if kind == "tones" else 0xFFFFFF) and (int(row[0]) or kind == "status") and row[1]:
                good.append((NAME_TYPES[kind], kind, int(row[0]), row[1][:60]))
            elif any(row):
                skipped += 1
        if not good:
            raise Bad("No usable rows. Each line needs an ID, a comma, then a name, such as 4001,Engine 1.")
        if not self.role.get("admin") and self.role["tgs"] is not None:
            raise Bad("Importing names needs a role that includes every talkgroup.")
        with lock:
            db.execute("BEGIN")
            for table, *row in good:
                db.execute("DELETE FROM dropped WHERE type=? AND id=?", row[:2])
                db.execute(f"INSERT OR REPLACE INTO {table} VALUES(?,?,?)", row)
            db.execute("COMMIT")
        for t in ("radio", "mdc"):
            alerts.named(t, [i for _, k, i, _ in good if k == t])
        self.reply({"added": len(good), "skipped": skipped})

    def save_logo(self, b):
        if not b.get("image"):
            if os.path.exists(P("logo")):
                os.remove(P("logo"))
            return self.reply({"look": look()})
        try:
            data = base64.b64decode(str(b["image"]).partition(",")[2], validate=True)
        except ValueError:
            data = b""
        if not image_type(data) or len(data) > 500_000:
            raise Bad("Use a PNG, JPEG or WebP image under 500 KB.")
        with open(P("logo.tmp"), "wb") as f:
            f.write(data)
        os.replace(P("logo.tmp"), P("logo"))
        self.reply({"look": look()})

    def clear_alarm(self, _):
        seen = shown_state(self.role)["alarms"]
        with lock:
            radio.alarms[:] = [a for a in radio.alarms if a not in seen]
        radio.changed()
        self.reply({"ok": True})

    def restart(self, _):
        self.reply({"ok": True})
        radio.apply(restart_all=True)


class Server(ThreadingHTTPServer):
    daemon_threads = True
    public = False
    request_queue_size = 32

    def handle_error(self, request, address):
        e = sys.exc_info()[1]
        if not isinstance(e, (OSError, ssl.SSLError)):
            super().handle_error(request, address)


restore = None  # (backup, parts), set when someone restores one


def command(args):
    """Used by the installer and the command line tool, which run this as the convwatch user."""
    if args[0] == "set-password":  # [username], password on standard input
        u = people.admin_password(users.clean_name(args[1]) if len(args) > 1 else "", sys.stdin.readline().rstrip("\n"))
        print(u["name"])
        audit.write("root", "command line", "", f"Set the password of {u['name']}")
    elif args[0] == "has-users":
        sys.exit(0 if people.any() else 1)
    elif args[0] == "users":
        for u in people.users if people.any() else []:
            print(f"{u['name']:<24} {people.role(u)['name']:<16} {'turned off' if u['off'] else 'last seen ' + time.strftime('%Y-%m-%d %H:%M', time.localtime(u['seen'])) if u.get('seen') else 'never signed in'}")
    elif args[0] == "passkey-link":
        if not settings["public_host"]:
            raise Bad("Set up the tunnel first: sudo convwatch tunnel")
        u = people.named(args[1]) if len(args) > 1 else people.get(people.owner() or "")
        if not u:
            raise Bad("There is no user by that name. See: sudo convwatch users")
        print(pk.make_link(settings["public_host"], u["id"]))
        audit.write("root", "command line", "", f"Made a passkey link for {u['name']}")
    elif args[0] == "passkey-remove":
        pk.remove(args[1])
        audit.write("root", "command line", "", "Removed a passkey")
    elif args[0] == "set":
        before = audit.snap(people)
        store_settings(clean_settings(dict([args[1].split("=", 1)])))
        for line in audit.compare(before, audit.snap(people)):
            audit.write("root", "command line", "", line)
    else:
        raise Bad("Unknown command.")


def main():
    if sys.argv[1:]:
        try:
            return command(sys.argv[1:])
        except Bad as e:
            sys.exit(str(e))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))  # a crash of this program or a decoder must not write its memory to the disk
    try:
        save_keys()
    except OSError as e:  # without a place in memory protected keys stay out of reach, but the rest must run
        log("keys:", repr(e))
        core.ring.secret = core.ring.vault = None
        keys.update({k: {**v, "key": ""} for k, v in keys.items()})
    radio.tidy_journals()
    srv = Server(("0.0.0.0", PORT), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(CERT, CERTKEY)
    # The handshake runs in each connection's own thread, so one stalled client cannot block the rest.
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
    public = Server(("127.0.0.1", PUBLIC_PORT), Handler)
    public.public = True
    threading.Thread(target=public.serve_forever, daemon=True).start()
    radio.modem.start()
    alerts.start(radio.trouble, radio.active)
    reports.start(UNDECODED)
    mqtt.start(radio.status, radio.trouble, radio.active, radio.alarms)
    for fn in (radio.apply, radio.pause_loop, cleanup_loop, transcribe.loop, transcribe.look_for_morse, noise.loop, recaps.loop, health.loop, vault.loop, attention.loop):
        threading.Thread(target=fn, daemon=True).start()

    def quit_(*_):
        threading.Thread(target=srv.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, quit_)
    signal.signal(signal.SIGINT, quit_)
    log(f"ConvWatch on https://0.0.0.0:{PORT}")
    srv.serve_forever()
    radio.shutdown()
    health.flush()
    if restore:
        backup.apply(*restore)
        log("restarting with the restored backup")
        sys.stderr.flush()
        os._exit(0)


if __name__ == "__main__":
    main()
