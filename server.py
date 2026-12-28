#!/usr/bin/env python3
"""ConvWatch: runs DSD-neo on one conventional P25, DMR or analog channel, logs calls, serves the web GUI.

Two listeners: HTTPS on the local network (password), and plain HTTP on loopback for a
Cloudflare tunnel (passkeys only, and no access to keys or system tasks). Keys, settings, recordings and the call log live in the data
directory, never in the source tree.
"""
import array, base64, collections, csv, hashlib, hmac, io, json, os, queue, re, secrets, select, shutil
import signal, socket, sqlite3, ssl, subprocess, sys, threading, time
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import hardware, mmdvm, passkeys, signaling

APP = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("CONVWATCH_DATA", "/var/lib/convwatch")
DSD = os.environ.get("CONVWATCH_DSD", "/opt/dsd-neo/bin/dsd-neo")
PORT = int(os.environ.get("CONVWATCH_PORT", "8443"))
PUBLIC_PORT = int(os.environ.get("CONVWATCH_PUBLIC_PORT", "8090"))
CERT = os.environ.get("CONVWATCH_CERT", "/etc/convwatch/cert.pem")
CERTKEY = os.environ.get("CONVWATCH_CERTKEY", "/etc/convwatch/key.pem")
ADMIN = os.environ.get("CONVWATCH_ADMIN", "/var/lib/convwatch-admin")
ADMIN_ACTIONS = ("update", "rtl-driver", "serial-setup", "reboot", "tunnel-on", "tunnel-off")
API_PORT, AUDIO_PORT, MODEM_PORT = 9911, 23456, 7355  # analog audio arrives on AUDIO_PORT + 2
os.umask(0o077)
REC = os.path.join(DATA, "recordings")
os.makedirs(REC, exist_ok=True)
P = lambda name: os.path.join(DATA, name)

DEFAULTS = {
    "name": "P25 Repeater", "frequency_mhz": None, "mode": "p25", "nac": "", "source": "rtl",
    "color_code": "", "slot": "both", "tone": "", "squelch": "auto", "squelch_margin": 0, "analog_width": "wide",
    "device": "0", "gain": 0, "ppm": 0, "auto_ppm": False, "modulation": "c4fm", "bias_tee": False,
    "modem_port": "", "modem_baud": 115200, "modem_offset": 0, "modem_level": 50, "modem_invert": False,
    "audio_days": 30, "max_gb": 8, "log_days": 365, "auto_update": False, "public_host": "",
    "department": "", "accent": "green", "theme": "system",
}


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def write_private(path, text):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except FileNotFoundError:
        return default


class Bad(Exception):
    """A request the user can fix; the text is shown in the GUI."""


# ---------------------------------------------------------------- settings and keys
lock = threading.RLock()
settings = {**DEFAULTS, **read_json(P("settings.json"), {})}
keys = read_json(P("keys.json"), {})  # {"0001": {"label": str, "key": 64 hex}}


def number(v, lo, hi, what, kind=float):
    try:
        n = kind(v)
    except (TypeError, ValueError):
        raise Bad(f"{what} must be a number.")
    if not lo <= n <= hi:
        raise Bad(f"{what} must be between {lo} and {hi}.")
    return n


def clean_settings(new):
    s = dict(settings)
    s.update({k: v for k, v in new.items() if k in DEFAULTS})
    s["name"] = str(s["name"]).strip()[:60] or DEFAULTS["name"]
    if s["frequency_mhz"] in (None, ""):
        s["frequency_mhz"] = None
    else:
        s["frequency_mhz"] = round(number(s["frequency_mhz"], 24, 1766, "Frequency (MHz)"), 6)
    s["device"] = str(s["device"]).strip() or "0"
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", s["device"]):
        raise Bad("Dongle must be an index such as 0, or its serial number.")
    s["gain"] = number(s["gain"], 0, 49, "Gain", int)
    s["ppm"] = number(s["ppm"], -200, 200, "PPM", int)
    s["nac"] = str(s["nac"]).strip().upper().removeprefix("0X")
    if s["nac"] in ("F7E", "F7F"):  # the P25 codes that mean "any NAC"
        s["nac"] = ""
    if s["nac"] and not (re.fullmatch(r"[0-9A-F]{1,3}", s["nac"]) and 0 < int(s["nac"], 16) < 0xFFF):
        raise Bad("NAC must be hex, 001 to FFE. Leave it blank to accept any.")
    if s["mode"] not in ("p25", "dmr", "both", "analog"):
        raise Bad("Unknown channel type.")
    s["color_code"] = str(s["color_code"]).strip()
    if s["color_code"]:
        s["color_code"] = str(number(s["color_code"], 0, 15, "Color code", int))
    if s["slot"] not in ("both", "1", "2") or s["squelch"] not in ("auto", "noise") or \
            s["analog_width"] not in ("wide", "narrow"):
        raise Bad("Unknown channel option.")
    s["squelch_margin"] = number(s["squelch_margin"], 0, 30, "Squelch margin (dB)", int)
    if 0 < s["squelch_margin"] < 3:
        raise Bad("Squelch margin must be 3 to 30 dB, or 0 for the default.")
    s["tone"] = str(s["tone"]).strip().upper()
    if re.fullmatch(r"\d{2,3}(\.\d)?", s["tone"]) and 60 <= float(s["tone"]) <= 260:
        s["tone"] = f"{float(s['tone']):.1f}"
    elif s["tone"] and not re.fullmatch(r"D[0-7]{3}[NI]", s["tone"]):
        raise Bad("Tone must be a CTCSS tone such as 100.0, or a DCS code such as D023N.")
    if s["modulation"] not in ("c4fm", "cqpsk", "auto"):
        raise Bad("Unknown modulation.")
    if s["source"] not in ("rtl", "mmdvm"):
        raise Bad("Unknown receiver type.")
    if s["source"] == "mmdvm" and s["mode"] != "p25":
        raise Bad("An MMDVM board only works for P25 here. Use an RTL-SDR for DMR or analog.")
    for k in ("bias_tee", "auto_update", "auto_ppm", "modem_invert"):
        s[k] = bool(s[k])
    s["modem_port"] = str(s["modem_port"]).strip()
    if s["source"] == "mmdvm" and not re.fullmatch(r"/dev/[A-Za-z0-9._:/+-]{1,150}", s["modem_port"]):
        raise Bad("Choose the modem's serial port, such as /dev/ttyACM0.")
    s["modem_baud"] = number(s["modem_baud"], 1, 10 ** 7, "Modem speed", int)
    if s["modem_baud"] not in mmdvm.BAUDS:
        raise Bad("Modem speed must be 115200, 230400 or 460800.")
    s["modem_offset"] = number(s["modem_offset"], -10000, 10000, "Receive offset (Hz)", int)
    s["modem_level"] = number(s["modem_level"], 1, 100, "Receive level (%)", int)
    s["department"] = str(s["department"]).strip()[:60]
    if s["accent"] not in ("green", "teal", "blue", "indigo", "violet", "pink") or \
            s["theme"] not in ("system", "dark", "light"):
        raise Bad("Unknown color choice.")
    s["public_host"] = re.sub(r"^https?://|/.*$", "", str(s["public_host"]).strip().lower())
    if s["public_host"] and not re.fullmatch(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", s["public_host"]):
        raise Bad("Public address must be a full hostname, such as p25.example.com.")
    s["audio_days"] = number(s["audio_days"], 0, 3650, "Audio days", int)
    s["log_days"] = number(s["log_days"], 0, 3650, "Call log days", int)
    if s["log_days"] and (not s["audio_days"] or s["audio_days"] > s["log_days"]):
        raise Bad("The call log must be kept at least as long as the audio, or the audio has nothing to list it.")
    s["max_gb"] = number(s["max_gb"], 0.1, 4000, "Storage limit (GB)")
    return s


KEY_TYPES = {  # name: (title, hex digits, algorithm IDs in P25 and DMR)
    "aes256": ("AES-256", 64, (0x84, 0x25)),
    "des": ("DES", 16, (0x81, 0x9F, 0x22)),  # DES-OFB and DES-XL use the same 56-bit key
    "adp": ("ADP / RC4", 10, (0xAA, 0x21)),
}
TYPE_OF = {alg: name for name, t in KEY_TYPES.items() for alg in t[2]}


def key_cells(kid, kind):
    # DSD-neo keeps one flat keyring and spreads an AES key over four slots of it.
    return {(kid + n) & 0xFFFF for n in ((0, 0x101, 0x201, 0x301) if kind == "aes256" else (0,))}


def have_key(alg, kid):
    k = keys.get(f"{kid or 0:04X}")
    return bool(k) and k.get("type", "aes256") == TYPE_OF.get(alg)


def add_key(kid_text, label, kind, material, replace):
    kid_text = str(kid_text).strip().upper().removeprefix("0X")
    if not re.fullmatch(r"[0-9A-F]{1,4}", kid_text):
        raise Bad("Key ID must be 0000 to FFFF hex (0 to 65535 decimal).")
    kid, label = int(kid_text, 16), str(label).strip()[:60]
    name = f"{kid:04X}"
    with lock:
        if replace is not None and replace not in keys:
            raise Bad("That key was removed. Add it again.")
        if name in keys and name != replace:
            raise Bad(f"Key ID {name} is already in the list. Edit that one instead.")
        hexkey = re.sub(r"[\s:,-]", "", str(material)).lower().removeprefix("0x")
        if replace is not None and not hexkey:  # editing the name or ID only
            hexkey, kind = keys[replace]["key"], keys[replace].get("type", "aes256")
        if kind not in KEY_TYPES:
            raise Bad("Choose a key type.")
        title, digits, _ = KEY_TYPES[kind]
        if not re.fullmatch(r"[0-9a-f]*", hexkey):
            raise Bad("Keys use only the digits 0 to 9 and the letters A to F.")
        if len(hexkey) != digits:
            raise Bad(f"{'An' if title[0] == 'A' else 'A'} {title} key is {digits} hex digits. That was {len(hexkey)}.")
        for other, v in keys.items():
            if other != replace and key_cells(int(other, 16), v.get("type", "aes256")) & key_cells(kid, kind):
                raise Bad(f"Key ID {name} clashes with {other} inside the decoder, which cannot hold both. "
                          "Remove one of them.")
        old = keys.pop(replace, None) if replace is not None else None
        keys[name] = {"label": label, "type": kind, "key": hexkey}
        save_keys()
    return name, not old or old["key"] != hexkey or replace != name


def key_list():
    heard = {x["kid"]: x for x in q("SELECT kid, COUNT(*) AS calls, MAX(start) AS last FROM calls WHERE enc GROUP BY kid")}
    with lock:
        return [{"kid": k, "label": v["label"], "type": v.get("type", "aes256"),
                 "calls": heard.get(int(k, 16), {}).get("calls", 0), "last": heard.get(int(k, 16), {}).get("last")}
                for k, v in sorted(keys.items())]


def save_keys():
    write_private(P("keys.json"), json.dumps(keys))
    rows = ["keyid(hex),value0,value1,value2,value3"]
    rows += [",".join([k] + [v["key"][i:i + 16] for i in range(0, len(v["key"]), 16)]) for k, v in sorted(keys.items())]
    write_private(P("keys.csv"), "\n".join(rows) + "\n")


# ---------------------------------------------------------------- database
db = sqlite3.connect(P("calls.db"), check_same_thread=False, isolation_level=None)
db.row_factory = sqlite3.Row
db.executescript("""
PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;
CREATE TABLE IF NOT EXISTS calls(
  id INTEGER PRIMARY KEY, uid TEXT UNIQUE, start INTEGER, end INTEGER, src INTEGER, tgt INTEGER,
  kind TEXT, emergency INTEGER DEFAULT 0, enc INTEGER DEFAULT 0, alg INTEGER, kid INTEGER, nac INTEGER,
  freq INTEGER, talker TEXT DEFAULT '', detail TEXT DEFAULT '', wav TEXT, ms INTEGER);
CREATE INDEX IF NOT EXISTS calls_start ON calls(start);
CREATE INDEX IF NOT EXISTS calls_src ON calls(src);
CREATE TABLE IF NOT EXISTS names(type TEXT, id INTEGER, name TEXT, PRIMARY KEY(type, id));
CREATE INDEX IF NOT EXISTS calls_tgt ON calls(tgt);
""")
for column in ("proto TEXT DEFAULT 'P25'", "slot INTEGER", "cc INTEGER", "tone TEXT",  # added after the first release
               "to_radio INTEGER DEFAULT 0", "sig TEXT", "status INTEGER", "times INTEGER DEFAULT 1", "lat REAL", "lon REAL"):
    if column.split()[0] in {r["name"] for r in db.execute("PRAGMA table_info(calls)")}:
        continue
    db.execute("ALTER TABLE calls ADD COLUMN " + column)
    if column.startswith("to_radio"):
        db.execute("UPDATE calls SET to_radio=1 WHERE kind='private'")
    if column.startswith("lon"):  # older rows kept the position only as text
        for r in db.execute("SELECT id,detail FROM calls WHERE detail LIKE '%GPS:%'").fetchall():
            m = re.search(r"\s*GPS:.*?\((-?\d+\.\d+)[^,]*, (-?\d+\.\d+)[^)]*\)", r["detail"])
            if m:
                db.execute("UPDATE calls SET lat=?,lon=?,detail=? WHERE id=?",
                           (float(m[1]), float(m[2]), r["detail"].replace(m[0], "").strip(), r["id"]))
db.execute("CREATE INDEX IF NOT EXISTS calls_place ON calls(start) WHERE lat IS NOT NULL")


def q(sql, *args):
    with lock:
        return [dict(r) for r in db.execute(sql, args).fetchall()]


def names():
    out = {"radio": {}, "tg": {}, "status": {}}
    for r in q("SELECT * FROM names"):
        out[r["type"]][r["id"]] = r["name"]
    return out


# ---------------------------------------------------------------- live fan-out
class Hub:
    """Fan-out to browser connections; a slow browser loses old items, never blocks the decoder."""

    def __init__(self, size):
        self.size, self.subs, self.mu = size, set(), threading.Lock()

    def open(self):
        s = queue.Queue(self.size)
        with self.mu:
            self.subs.add(s)
        return s

    def close(self, s):
        with self.mu:
            self.subs.discard(s)

    def send(self, item):
        with self.mu:
            for s in self.subs:
                while True:
                    try:
                        s.put_nowait(item)
                        break
                    except queue.Full:
                        try:
                            s.get_nowait()
                        except queue.Empty:
                            pass


live, audio = Hub(100), Hub(25)
state = {"decoder": "starting", "message": "", "calls": [], "snr": None, "cfo": None, "voice_errs": None,
         "gain": None, "modem": None, "modem_text": "", "alarm": None}


def set_state(**kw):
    if any(state.get(k) != v for k, v in kw.items()):
        state.update(kw)
        live.send({"t": "state", "d": dict(state)})


# ---------------------------------------------------------------- decoder
class Decoder:
    ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

    def __init__(self):
        self.proc, self.wake, self.log = None, threading.Event(), collections.deque(maxlen=400)
        self.stopping, self.changed, self.nac = False, False, None

    def note(self, line):
        if line:
            self.log.append(line[:300])

    def argv(self):
        s = settings
        bias = ":bias=on" if s["bias_tee"] else ""
        source = f"rtl:{s['device']}:{s['frequency_mhz']:.6f}M:{s['gain']}:{s['ppm']}:48:0:1{bias}"
        test = os.environ.get("CONVWATCH_TEST_IQ")
        if s["source"] == "mmdvm":
            source, test = f"tcp:127.0.0.1:{MODEM_PORT}", None
        a = [DSD] + (["--iq-replay", test, "--iq-replay-rate", "realtime"] if test else ["-i", source])
        if s["source"] == "rtl" and s["auto_ppm"]:
            a.append("--auto-ppm")
        # Locked C4FM matters: with automatic modulation DSD-neo often misses the header that
        # starts a call after idle time, which mutes the start of an encrypted call.
        a.append({"p25": "-f1", "dmr": "-fs", "both": "-ft", "analog": "-fA"}[s["mode"]])
        if s["mode"] in ("p25", "both"):
            a += {"c4fm": ["-mc"], "cqpsk": ["-mq"], "auto": []}[s["modulation"]]
            if s["nac"]:
                a += ["--nac-allow", s["nac"].zfill(3)]
        elif s["mode"] == "dmr":
            a.append("-mc")
        if s["mode"] in ("dmr", "both"):
            if s["color_code"]:
                a += ["--dcc-allow", s["color_code"]]
            if s["slot"] != "both":
                a += ["--slot-allow", s["slot"]]
        if s["mode"] == "analog":
            a += ["--squelch", s["squelch"] + (f"+{s['squelch_margin']}" if s["squelch_margin"] else ""),
                  "--nfm-bandwidth-hz", {"wide": "16000", "narrow": "11000"}[s["analog_width"]],
                  "--analog-record-max-gap-ms", "1000"]
            if s["tone"]:
                a += ["--tone-allow", s["tone"]]
        a += ["-o", f"udp:127.0.0.1:{AUDIO_PORT}", "-P", "-7", REC, "--wav-journal", P("journal.jsonl"),
              "--api", str(API_PORT), "--api-token-file", P("api.token")]
        if keys and s["mode"] != "analog":
            a += ["-K", P("keys.csv")]
        return a

    def restart(self):
        self.changed = True
        self.wake.set()
        p = self.proc
        if p and p.poll() is None:
            p.terminate()

    def explain(self, code):
        text = "\n".join(self.log).lower()
        if "usb_claim_interface" in text or "resource busy" in text or "device or resource busy" in text:
            return "The RTL-SDR is in use by another program. Stop that program, or unplug and replug the dongle."
        if "no supported devices" in text or "no matching" in text or "no rtl" in text or "no device" in text:
            return "No RTL-SDR found. Check that the dongle is plugged in."
        if "permission" in text or "access denied" in text:
            return "No permission to open the RTL-SDR. Unplug and replug it, or restart the server."
        return f"The decoder stopped (exit code {code}). See the decoder log under Settings."

    def run(self):
        delay = 3
        while not self.stopping:
            self.wake.clear()
            self.changed = False
            if not settings["frequency_mhz"]:
                set_state(decoder="setup", message="Enter the repeater output frequency in Settings to start.")
                self.wake.wait()
                continue
            modem.configure({"port": settings["modem_port"], "baud": settings["modem_baud"],
                             "freq": round(settings["frequency_mhz"] * 1e6) + settings["modem_offset"],
                             "invert": settings["modem_invert"], "level": settings["modem_level"]}
                            if settings["source"] == "mmdvm" else None)
            write_private(P("api.token"), secrets.token_hex(24) + "\n")
            self.log.clear()
            started = time.time()
            set_state(decoder="starting", message="", calls=[])
            try:
                with lock:
                    argv = self.argv()
                self.proc = subprocess.Popen(argv, cwd=DATA, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                             stderr=subprocess.STDOUT)
            except OSError as e:
                set_state(decoder="error", message=f"Cannot start the decoder: {e}")
                self.wake.wait(30)
                continue
            for raw in self.proc.stdout:
                line = self.ANSI.sub("", raw.decode("utf-8", "replace")).strip()
                if line.startswith("CW-"):
                    on_signal(line, self.nac)
                    continue
                if m := re.search(r"NAC/CC: ([0-9A-F]{3});", line):
                    self.nac = int(m[1], 16)
                self.note(line)
            code = self.proc.wait()
            if self.stopping:
                return
            if self.changed:
                delay = 3
                continue
            set_state(decoder="error", message=self.explain(code), calls=[])
            delay = 3 if time.time() - started > 60 else min(delay * 2, 60)
            self.wake.wait(delay)

    def stop(self):
        self.stopping = True
        self.wake.set()
        p = self.proc
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(8)
            except subprocess.TimeoutExpired:
                p.kill()


decoder = Decoder()


def on_modem(ok, text):
    decoder.note(text)
    set_state(modem=ok, modem_text=text)


modem = mmdvm.Source(MODEM_PORT, on_modem, decoder.note)


def tone_text(row):
    v = row.get("receive_value") or 0
    if not row.get("receive_known"):
        return ""
    return {4: f"CTCSS {v / 10:.1f}", 5: f"DCS D{v >> 1:03o}{'NI'[v & 1]}"}.get(row.get("receive_kind"), "")


def call_kind(row):
    if row.get("analog_mode"):
        return "analog"
    text = row.get("event", "")
    for word, kind in (("Private", "private"), ("Group", "group"), ("Telephone", "phone"), ("Interconnect", "phone")):
        if word in text:
            return kind
    return {2: "voice", 3: "data", 4: "control"}.get(row.get("category"), "other")


recent = {}  # signaling block -> [row id, when last heard]: radios send each one several times


def on_signal(line, nac):
    m, now = signaling.decode(line), time.time()
    if not m or (settings["nac"] and nac != int(settings["nac"], 16)):
        return
    with lock:
        for k in [k for k, v in recent.items() if now - v[1] > 30]:
            del recent[k]
        if line in recent:
            recent[line][1] = now
            db.execute("UPDATE calls SET times=times+1,end=? WHERE id=?", (int(now), recent[line][0]))
        elif m["sig"] == "other" and len(recent) > 20:
            return  # a trunked control channel would fill the log
        else:
            alarm = m["sig"] == "emergency"
            row = db.execute("""INSERT INTO calls(uid,start,end,src,tgt,kind,to_radio,sig,status,emergency,nac,freq,detail,proto)
                VALUES(?,?,?,?,?,'signal',?,?,?,?,?,?,?,'P25')""",
                             (f"sig-{secrets.token_hex(8)}", int(now), int(now), m["src"], m["tgt"], int(m["to_radio"]),
                              m["sig"], m["status"], int(alarm), nac, round(settings["frequency_mhz"] * 1e6), m["title"]))
            recent[line] = [row.lastrowid, now]
            if alarm:
                set_state(alarm={"src": m["src"], "tgt": m["tgt"], "at": int(now), "voice": False})
    live.send({"t": "calls"})


def on_event(row):
    analog = bool(row.get("analog_mode"))
    if row.get("category") not in (2, 3, 4) or \
            not (analog or row.get("source_id") or row.get("target_id") or row.get("text")):
        return
    # The recording journal names the ring as 16 hex digits, the API as decimal.
    uid = f"{int(row['ring']):016X}-{row['slot']}-{row['push']}"
    enc = 1 if row.get("enc") else 0
    end = row.get("event_time") or int(time.time())
    pos = row.get("pos") or {}
    detail = " ".join(x for x in (row.get("text"), None if pos else row.get("gps")) if x)
    if row["category"] != 2 and not detail:
        detail = re.sub(r"^\S+ \S+ ", "", row.get("event", "")).strip()
    code = {row.get("access_code_kind"): row.get("access_code")}  # 1 is a DMR color code, 2 a P25 NAC
    dmr = row.get("access_code_kind") == 1 or " DMR " in row.get("event", "")
    with lock:
        db.execute(
            """INSERT INTO calls(uid,start,end,src,tgt,kind,emergency,enc,alg,kid,nac,freq,talker,detail,proto,slot,cc,tone,to_radio,lat,lon)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(uid) DO UPDATE SET start=excluded.start,end=excluded.end,
            src=excluded.src,tgt=excluded.tgt,kind=excluded.kind,emergency=excluded.emergency,enc=excluded.enc,
            alg=excluded.alg,kid=excluded.kid,nac=excluded.nac,freq=excluded.freq,talker=excluded.talker,
            detail=excluded.detail,proto=excluded.proto,slot=excluded.slot,cc=excluded.cc,tone=excluded.tone,
            to_radio=excluded.to_radio,lat=excluded.lat,lon=excluded.lon""",
            (uid, row.get("event_start_time") or end, end, row.get("source_id") or 0, row.get("target_id") or 0,
             call_kind(row), 1 if row.get("emergency") else 0, enc, row.get("enc_alg") if enc else None,
             row.get("enc_key") if enc else None,
             code.get(2),
             row.get("freq_hz") or round(settings["frequency_mhz"] * 1e6), row.get("alias") or "", detail[:500],
             "Analog" if analog else "DMR" if dmr else "P25",
             (row.get("receive_slot") or row["slot"] + 1) if dmr else None, code.get(1), tone_text(row) if analog else None,
             int(call_kind(row) == "private"), pos.get("lat"), pos.get("lon")))
    if row.get("emergency"):
        set_state(alarm={"src": row.get("source_id") or 0, "tgt": row.get("target_id") or 0, "at": end, "voice": True})
    live.send({"t": "calls"})


def on_message(m):
    t = m.get("type")
    if t == "event":
        on_event(m["row"])
    elif t == "call":
        set_state(calls=[{
            "src": a["src_id"], "tgt": a["tg_id"], "enc": a["enc"], "alg": a["algid"], "kid": a["kid"],
            "emergency": a["emergency"], "ms": a["elapsed_ms"], "slot": a["slot"] + 1 if a["protocol_label"] == "DMR" else None,
            "kind": "analog" if a["analog_mode"] else "private" if a["kind"] == 3 else "group",
            "tone": tone_text(a) if a["analog_mode"] else "",
            "have_key": not a["enc"] or have_key(a["algid"], a["kid"])}
            for a in m["slots"] if a["state"] == 2])
    elif t == "metrics":
        r = lambda v, n=1: None if v is None else round(v, n)
        gain = m.get("tuner_gain_tenth_db")
        set_state(snr=r(m.get("snr_db")), cfo=r(m.get("cfo_hz"), 0), gain=None if gain is None else gain / 10)
    elif t == "quality":
        v = m.get("p1_voice") or {}
        set_state(voice_errs=round(v["errs_per_frame"], 2) if v.get("valid") else None)


def api_loop():
    while not decoder.stopping:
        try:
            with socket.create_connection(("127.0.0.1", API_PORT), 3) as s:
                s.settimeout(20)
                f = s.makefile("rwb")
                f.readline()
                token = open(P("api.token")).read().strip()
                for c in ({"id": 1, "cmd": "auth", "params": {"token": token}},
                          {"id": 2, "cmd": "subscribe", "topics": ["call", "event", "metrics", "quality"]}):
                    f.write(json.dumps(c).encode() + b"\n")
                f.flush()
                for line in f:
                    m = json.loads(line)
                    if m.get("ok") is False:
                        raise OSError(m.get("error"))
                    if m.get("id") == 2:
                        set_state(decoder="running", message="")
                    on_message(m)
        except (OSError, ValueError, KeyError) as e:
            if not isinstance(e, (ConnectionRefusedError, TimeoutError)):
                log("decoder API:", repr(e))
        time.sleep(1)


def journal_loop():
    """Tie finished recordings to call rows. The offset is kept so a restart never drops one."""
    path, mark = P("journal.jsonl"), P("journal.offset")
    try:
        offset = int(open(mark).read())
    except (FileNotFoundError, ValueError):
        offset = 0
    waiting, by_id = {}, {}  # recordings whose call row has not arrived yet; pending ids
    while True:
        try:
            if os.path.getsize(path) < offset:
                offset = 0
            with open(path, "rb") as f:
                f.seek(offset)
                for line in f:
                    if not line.endswith(b"\n"):
                        break
                    offset += len(line)
                    try:
                        r = json.loads(line)
                    except ValueError:
                        continue
                    if r.get("type") == "publish":
                        by_id[r["id"]] = r
                        if len(by_id) > 200:
                            by_id.pop(next(iter(by_id)))
                        if r.get("row"):
                            waiting[r["id"]] = (r, time.time())
                    elif r.get("type") == "link" and r.get("id") in by_id:
                        p = {**by_id[r["id"]], **{k: r[k] for k in ("instance", "slot", "row") if k in r}}
                        waiting[r["id"]] = (p, time.time())
        except FileNotFoundError:
            pass
        for i, (r, seen) in list(waiting.items()):
            uid = f"{r['instance']}-{r['slot']}-{r['row']}"
            wav = os.path.basename(r["file"])
            with lock:
                hit = db.execute("UPDATE calls SET wav=?, ms=? WHERE uid=?", (wav, r["duration_ms"], uid)).rowcount
                if not hit and time.time() - seen > 10:  # the event was missed: rebuild the row from the journal
                    num = lambda v: int(v) if str(v).isdigit() else 0
                    db.execute("INSERT OR IGNORE INTO calls(uid,start,end,src,tgt,kind,wav,ms) VALUES(?,?,?,?,?,?,?,?)",
                               (uid, r["start"], r["t"], num(r["source"]), num(r["target"]), "voice", wav,
                                r["duration_ms"]))
                    hit = 1
            if hit:
                del waiting[i]
                live.send({"t": "calls"})
        if not waiting:
            write_private(mark, str(offset))
        time.sleep(0.5)


def audio_loop():
    """Turn whatever the decoder sends into one format for browsers: 8 kHz mono."""
    socks = {}
    for port in (AUDIO_PORT, AUDIO_PORT + 2):
        socks[port] = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        socks[port].bind(("127.0.0.1", port))
    while True:
        for sock in select.select(list(socks.values()), [], [])[0]:
            data = sock.recv(65536)
            pcm = array.array("h", data[:len(data) // 2 * 2])
            if sock is socks[AUDIO_PORT + 2]:  # analog: 48 kHz mono
                pcm = array.array("h", (sum(pcm[i:i + 6]) // 6 for i in range(0, len(pcm) - 5, 6)))
            elif settings["mode"] in ("dmr", "both") and len(pcm) == 320:  # two slots side by side
                pcm = array.array("h", ((a + b) // 2 for a, b in zip(pcm[::2], pcm[1::2])))
            audio.send(pcm.tobytes())


def rec_path(name):
    if not name or os.path.basename(name) != name or not name.endswith(".wav"):
        return None
    p = os.path.join(REC, name)
    return p if os.path.isfile(p) else None


def remove_wav(name):
    p = rec_path(name)
    if p:
        os.remove(p)


tidy = threading.Event()


def cleanup_loop():
    while True:
        try:
            now = int(time.time())
            if settings["audio_days"]:
                for r in q("SELECT id,wav FROM calls WHERE wav IS NOT NULL AND start<?",
                           now - settings["audio_days"] * 86400):
                    remove_wav(r["wav"])
                    q("UPDATE calls SET wav=NULL WHERE id=?", r["id"])
            if settings["log_days"]:
                q("DELETE FROM calls WHERE wav IS NULL AND start<?", now - settings["log_days"] * 86400)
            files = sorted((e.stat().st_mtime, e.stat().st_size, e.name) for e in os.scandir(REC)
                           if e.name.endswith(".wav") and not e.name.startswith("TEMP_"))
            total, limit = sum(f[1] for f in files), settings["max_gb"] * 1e9
            free = shutil.disk_usage(REC).free
            for _, size, name in files:
                if total <= limit and free > 1e9:
                    break
                remove_wav(name)
                q("UPDATE calls SET wav=NULL WHERE wav=?", name)
                total, free = total - size, free + size
        except OSError as e:
            log("cleanup:", e)
        tidy.wait(600)
        tidy.clear()


# ---------------------------------------------------------------- login
SESSION, failures = 30 * 86400, []
# hash of token -> [expiry, password stamp or passkey id, public?]. Kept on disk so a restart signs nobody out.
sessions = read_json(P("sessions.json"), {})
token_hash = lambda token: hashlib.sha256(token.encode()).hexdigest()
pk = passkeys.Store(DATA, write_private)


def password_stamp():
    try:
        return os.stat(P("password")).st_mtime_ns
    except FileNotFoundError:
        return None


def session_ok(token, public):
    """A session dies with the password or passkey that made it, and never crosses listeners."""
    expiry, proof, was_public = sessions.get(token_hash(token), (0, None, None))
    if expiry < time.time() or was_public != public:
        return False
    return any(p["id"] == proof for p in pk.all()) if public else proof == password_stamp()


def new_session(proof, public):
    token = secrets.token_urlsafe(32)
    with lock:
        for t in [t for t, x in sessions.items() if x[0] < time.time()]:
            del sessions[t]
        sessions[token_hash(token)] = [time.time() + SESSION, proof, public]
        write_private(P("sessions.json"), json.dumps(sessions))
    return ("Set-Cookie", f"convwatch={token}; Path=/; Max-Age={SESSION}; Secure; HttpOnly; SameSite=Strict")


def hash_password(pw, salt=None):
    salt = salt or secrets.token_bytes(16)
    d = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1)
    return base64.b64encode(salt).decode() + "$" + base64.b64encode(d).decode()


def check_password(pw):
    try:
        stored = open(P("password")).read().strip()
    except FileNotFoundError:
        return False
    return hmac.compare_digest(hash_password(pw, base64.b64decode(stored.split("$")[0])), stored)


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
    return info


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
            "to_radio,sig,status,times,lat,lon"


def call_filter(a):
    where, args = ["1=1"], []
    g = lambda k: a.get(k, [""])[0].strip()
    if g("radio"):
        t = g("radio")
        if t.isdigit():
            where.append("(src=? OR (to_radio AND tgt=?))")
            args += [int(t), int(t)]
        else:
            where.append("src IN (SELECT id FROM names WHERE type='radio' AND name LIKE ?)")
            args.append(f"%{t}%")
    if g("tg").isdigit():
        where.append("tgt=? AND NOT to_radio")
        args.append(int(g("tg")))
    if g("slot") in ("1", "2"):
        where.append("slot=?")
        args.append(int(g("slot")))
    if g("tone"):
        where.append("tone=?")
        args.append(g("tone"))
    extra = {"signal": "kind='signal'", "location": "lat IS NOT NULL", "analog": "kind='analog'", "emergency": "emergency=1", "encrypted": "enc=1", "clear": "enc=0", "audio": "wav IS NOT NULL",
             "nokey": "enc=1 AND wav IS NULL", "private": "kind='private'", "group": "kind='group'",
             "data": "kind IN ('data','control')"}.get(g("type"))
    if extra:
        where.append(extra)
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
    return {k: settings[k] for k in ("department", "accent", "theme")} | {"logo": stamp}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60
    server_version, sys_version = "convwatch", ""

    def log_message(self, *a):
        pass

    def reply(self, body, ctype="application/json", code=200, headers=()):
        if not isinstance(body, bytes):
            body = json.dumps(body).encode()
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

    def authed(self):
        return session_ok(self.token(), self.server.public)

    def wrong_site(self):
        if self.server.public and self.headers.get("Host", "").lower() != settings["public_host"]:
            self.close_connection = True
            self.reply({"error": "Not found."}, code=404)
            return True

    def do_GET(self):
        if self.wrong_site():
            return
        u = urlsplit(self.path)
        a = parse_qs(u.query)
        static = {"/": ("index.html", "text/html; charset=utf-8"), "/app.js": ("app.js", "text/javascript"),
                  "/app.css": ("app.css", "text/css"), "/look.js": ("look.js", "text/javascript"), "/leaflet.js": ("leaflet/leaflet.js", "text/javascript"),
                  "/leaflet.css": ("leaflet/leaflet.css", "text/css")}
        try:
            if u.path in static:
                name, ctype = static[u.path]
                return self.reply(open(os.path.join(APP, "web", name), "rb").read(), ctype)
            if u.path == "/api/health" and not self.server.public and self.client_address[0] == "127.0.0.1":
                return self.reply({"decoder": state["decoder"], "message": state["message"], "snr": state["snr"],
                                   "modem": state["modem_text"]})
            if u.path == "/api/signin":
                return self.reply({"public": self.server.public, "look": look()})
            if u.path == "/logo":
                data = logo()
                return self.reply(data or b"", image_type(data) or "text/plain", 200 if data else 404)
            if not self.authed():
                return self.reply({"error": "Sign in first."}, code=401)
            if u.path == "/api/init":
                return self.reply({"settings": settings, "keys": key_list(), "look": look(), "names": names(), "state": state,
                                   "admin": admin_info(), "public": self.server.public,
                                   "passkeys": [{k: p.get(k) for k in ("id", "name", "added", "used")} for p in pk.all()]})
            if u.path == "/api/calls":
                w, args = call_filter(a)
                order = SORTS.get(a.get("sort", [""])[0], SORTS["newest"])
                skip = a.get("offset", ["0"])[0]
                return self.reply(q(f"SELECT {CALL_COLS} FROM calls WHERE {w} ORDER BY {order} LIMIT 100 OFFSET ?",
                                    *args, int(skip) if skip.isdigit() and len(skip) < 10 else 0))
            if u.path == "/api/calls.csv":
                return self.export(a)
            if u.path == "/api/stats":
                return self.stats()
            if u.path in ("/api/radios", "/api/talkgroups"):
                # Named IDs are listed even before they are heard.
                kind, col, more = (("radio", "src", "") if u.path == "/api/radios" else ("tg", "tgt", "AND NOT to_radio"))
                return self.reply(q(f"""SELECT i.id, COALESCE(c.calls,0) AS calls, COALESCE(c.ms,0) AS ms, c.first, c.last,
                    COALESCE(c.emergencies,0) AS emergencies, COALESCE(c.talker,'') AS talker, c.keys, c.radios
                    FROM (SELECT {col} AS id FROM calls WHERE {col}>0 {more} UNION SELECT id FROM names WHERE type='{kind}') i
                    LEFT JOIN (SELECT {col} AS id, COUNT(*) AS calls, SUM(ms) AS ms, MIN(start) AS first, MAX(start) AS last,
                    SUM(emergency) AS emergencies, MAX(talker) AS talker, COUNT(DISTINCT src) AS radios,
                    GROUP_CONCAT(DISTINCT CASE WHEN enc THEN COALESCE(kid,0) ELSE -1 END) AS keys FROM calls WHERE {col}>0 {more} GROUP BY {col}) c
                    ON c.id=i.id ORDER BY c.last IS NULL, c.last DESC, i.id"""))
            if u.path == "/api/locations":
                hours = a.get("hours", ["24"])[0]
                since = time.time() - (int(hours) if hours.isdigit() and len(hours) < 6 else 24) * 3600
                w, args = call_filter({"radio": a.get("radio", [""])})
                return self.reply(q(f"SELECT {CALL_COLS} FROM calls WHERE lat IS NOT NULL AND start>=? AND {w} "
                                    "ORDER BY id DESC LIMIT 2000", int(since), *args))
            if u.path == "/api/log":
                return self.reply({"lines": list(decoder.log)[-200:]})
            if u.path == "/api/admin":
                i = admin_info()
                try:
                    with open(os.path.join(ADMIN, "log.txt"), errors="replace") as f:
                        i["log"] = f.read()[-6000:]
                except OSError:
                    i["log"] = ""
                return self.reply(i)
            if u.path == "/api/hardware":
                return self.reply(hardware.passive())
            if u.path == "/api/names.csv":
                rows = q("SELECT type,id,name FROM names ORDER BY type,id")
                out = io.StringIO()
                csv.writer(out).writerows([["type", "id", "name"]] + [list(r.values()) for r in rows])
                return self.reply(out.getvalue().encode(), "text/csv",
                                  headers=[("Content-Disposition", "attachment; filename=convwatch-names.csv")])
            if u.path.startswith("/api/audio/"):
                return self.wav(u.path.rsplit("/", 1)[1], "download" in a)
            if u.path == "/api/live":
                return self.stream(live, "text/event-stream")
            if u.path == "/api/listen":
                return self.stream(audio, "application/octet-stream")
            self.reply({"error": "Not found."}, code=404)
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError, TimeoutError):
            self.close_connection = True

    def stats(self):
        day = time.localtime()
        midnight = int(time.mktime((day.tm_year, day.tm_mon, day.tm_mday, 0, 0, 0, 0, 0, -1)))
        r = q("""SELECT COALESCE(SUM(kind!='signal'),0) AS calls, COALESCE(SUM(ms),0) AS ms, COUNT(DISTINCT NULLIF(src,0)) AS radios,
              COALESCE(SUM(emergency),0) AS emergencies FROM calls WHERE start>=?""", midnight)[0]
        now = int(time.time()) // 3600 * 3600
        hours = {x["h"]: x["n"] for x in q("SELECT start/3600*3600 AS h, COUNT(*) AS n FROM calls WHERE start>=? GROUP BY h",
                                           now - 23 * 3600)}
        r["hours"] = [[h, hours.get(h, 0)] for h in range(now - 23 * 3600, now + 1, 3600)]
        used = sum(e.stat().st_size for e in os.scandir(REC) if e.is_file())
        r.update(used=used, free=shutil.disk_usage(REC).free)
        self.reply(r)

    def export(self, a):
        w, args = call_filter(a)
        n, out = names(), io.StringIO()
        c = csv.writer(out)
        c.writerow(["start", "seconds", "radio_id", "radio_name", "target_id", "target_name", "type", "emergency",
                    "encrypted", "algorithm", "key_id", "key_name", "nac", "color_code", "slot", "tone", "protocol",
                    "frequency_mhz", "recording", "detail", "status", "latitude", "longitude"])
        safe = lambda s: "'" + s if s and s[0] in "=+-@\t\r" else s  # spreadsheets run these as formulas
        for r in q(f"SELECT * FROM calls WHERE {w} ORDER BY id DESC", *args):
            who = n["radio"] if r["to_radio"] else n["tg"]
            c.writerow([time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["start"])),
                        "" if r["ms"] is None else r["ms"] / 1000, r["src"], safe(n["radio"].get(r["src"], "")), r["tgt"],
                        safe(who.get(r["tgt"], "")), r["kind"], r["emergency"], r["enc"],
                        "" if r["alg"] is None else f"{r['alg']:02X}", "" if r["kid"] is None else f"{r['kid']:04X}",
                        safe(keys.get(f"{r['kid'] or 0:04X}", {}).get("label", "") if r["enc"] else ""),
                        "" if r["nac"] is None else f"{r['nac']:03X}", r["cc"], r["slot"], r["tone"], r["proto"],
                        "" if not r["freq"] else r["freq"] / 1e6,
                        r["wav"] or "", safe(r["detail"] or ""), r["status"], r["lat"], r["lon"]])
        self.reply(out.getvalue().encode(), "text/csv", headers=[("Content-Disposition", "attachment; filename=calls.csv")])

    def wav(self, cid, download):
        r = q("SELECT wav FROM calls WHERE id=?", int(cid)) if cid.isdigit() else []
        path = rec_path(r[0]["wav"]) if r else None
        if not path:
            return self.reply({"error": "No recording for that call."}, code=404)
        data = open(path, "rb").read()
        h = [("Accept-Ranges", "bytes")]
        if download:
            h.append(("Content-Disposition", f'attachment; filename="{os.path.basename(path)}"'))
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range", ""))
        if m and (m[1] or m[2]):  # Safari will not play audio without range support
            size = len(data)
            lo = int(m[1]) if m[1] else max(0, size - int(m[2]))
            hi = min(int(m[2]), size - 1) if m[1] and m[2] else size - 1
            if lo > hi:
                return self.reply(b"", "audio/wav", 416, [("Content-Range", f"bytes */{size}")])
            return self.reply(data[lo:hi + 1], "audio/wav", 206, h + [("Content-Range", f"bytes {lo}-{hi}/{size}")])
        self.reply(data, "audio/wav", headers=h)

    def stream(self, hub, ctype):
        self.close_connection = True
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Connection", "close")
        self.common()
        self.end_headers()
        sse, sub = hub is live, hub.open()
        try:
            if sse:
                self.wfile.write(b"data: " + json.dumps({"t": "state", "d": state}).encode() + b"\n\n")
            check = 0
            while True:
                if time.time() > check:
                    if not self.authed():
                        break
                    check = time.time() + 5
                try:
                    item = sub.get(timeout=5)
                    self.wfile.write(b"data: " + json.dumps(item).encode() + b"\n\n" if sse else item)
                except queue.Empty:
                    # Keeps dead connections from piling up: a comment line, or 20 ms of silence.
                    self.wfile.write(b": ping\n\n" if sse else bytes(320))
                self.wfile.flush()
        finally:
            hub.close(sub)

    LOCAL_ONLY = {"/api/keys/add", "/api/keys/remove", "/api/admin", "/api/password", "/api/probe", "/api/passkeys/link",
                  "/api/passkeys/remove", "/api/tunnel"}

    def do_POST(self):
        if self.wrong_site():
            return
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if size > 2 ** 20 or self.headers.get("Content-Type", "").split(";")[0] != "application/json":
                self.close_connection = True
                return self.reply({"error": "Bad request."}, code=400)
            body = json.loads(self.rfile.read(size) or b"{}")
            if not isinstance(body, dict):
                raise ValueError
        except ValueError:
            self.close_connection = True
            return self.reply({"error": "Bad request."}, code=400)
        try:
            if self.server.public and self.path.startswith("/api/passkey/"):
                return self.passkey(self.path[13:], body)
            if self.path == "/api/login" and not self.server.public:
                return self.login(str(body.get("password", "")))
            if not self.authed():
                return self.reply({"error": "Sign in first."}, code=401)
            if self.server.public and self.path in self.LOCAL_ONLY:
                raise Bad("For safety, this only works on the server's own network.")
            fn = {"/api/logout": self.logout, "/api/settings": self.save_settings, "/api/keys/add": self.key_add,
                  "/api/keys/remove": self.key_remove, "/api/name": self.save_name, "/api/calls/delete": self.delete_call,
                  "/api/admin": self.admin, "/api/probe": self.probe,
                  "/api/names/import": self.import_names,
                  "/api/passkeys/link": self.passkey_link, "/api/passkeys/remove": self.passkey_remove,
                  "/api/tunnel": self.tunnel, "/api/restart": self.restart, "/api/alarm/clear": self.clear_alarm, "/api/logo": self.save_logo,
                  "/api/password": self.password}.get(self.path)
            if not fn:
                return self.reply({"error": "Not found."}, code=404)
            fn(body)
        except (Bad, passkeys.Refused) as e:
            self.reply({"error": str(e)}, code=400)
        except (BrokenPipeError, ConnectionResetError, ssl.SSLError, TimeoutError):
            self.close_connection = True

    def login(self, pw):
        now = time.time()
        failures[:] = [t for t in failures if t > now - 300]
        if len(failures) >= 10:
            raise Bad("Too many wrong passwords. Wait five minutes.")
        if not check_password(pw):
            failures.append(now)
            raise Bad("Wrong password.")
        self.reply({"ok": True}, headers=[new_session(password_stamp(), False)])

    def passkey(self, step, b):
        host = settings["public_host"]
        if step == "options":
            token = b.get("token")
            if token and not pk.link_ok(token):
                raise Bad("That link expired or was already used. Make a new one.")
            self.reply({"challenge": pk.challenge("new" if token else "login"), "rp": host})
        elif step == "register":
            pk.register(b, host)
            self.reply({"ok": True})
        elif step == "login":
            self.reply({"ok": True}, headers=[new_session(pk.sign_in(b, host), True)])
        else:
            self.reply({"error": "Not found."}, code=404)

    def passkey_link(self, _):
        if not settings["public_host"]:
            raise Bad("Set up the public address first. Passkeys belong to that address.")
        self.reply({"link": pk.make_link(settings["public_host"])})

    def passkey_remove(self, b):
        pk.remove(b.get("id"))
        self.reply({"ok": True})

    def tunnel(self, b):
        global settings
        if not b.get("on"):
            ask_admin("tunnel-off")
            return self.reply({"ok": True})
        m = re.search(r"eyJ[A-Za-z0-9_=-]{40,}", str(b.get("token", "")))
        if not m:
            raise Bad("Paste the tunnel token from Cloudflare. It starts with eyJ. The whole install command works too.")
        with lock:
            new = clean_settings({"public_host": b.get("public_host", "")})
            if not new["public_host"]:
                raise Bad("Enter the public address you set in Cloudflare.")
            write_private(P("tunnel.token"), m[0] + "\n")
            ask_admin("tunnel-on")
            settings = new
            write_private(P("settings.json"), json.dumps(settings, indent=1))
        self.reply({"ok": True})

    def logout(self, _):
        with lock:
            sessions.pop(token_hash(self.token()), None)
            write_private(P("sessions.json"), json.dumps(sessions))
        self.reply({"ok": True})

    def password(self, b):
        if not check_password(str(b.get("current", ""))):
            raise Bad("Current password is wrong.")
        if len(str(b.get("new", ""))) < 8:
            raise Bad("Use at least 8 characters.")
        write_private(P("password"), hash_password(str(b["new"])) + "\n")
        self.reply({"ok": True}, headers=[new_session(password_stamp(), False)])  # every other session just ended

    def save_settings(self, b):
        global settings
        if self.server.public:
            b = {k: v for k, v in b.items() if k not in ("public_host", "auto_update")}
        with lock:
            new = clean_settings(b)
            radio = ("mode", "color_code", "slot", "tone", "squelch", "squelch_margin", "analog_width", "frequency_mhz", "device", "gain", "ppm", "nac", "modulation", "bias_tee",
                     "source", "auto_ppm", "modem_port", "modem_baud", "modem_offset", "modem_level", "modem_invert")
            changed = any(new[k] != settings[k] for k in radio)
            settings = new
            write_private(P("settings.json"), json.dumps(settings, indent=1))
        if changed:
            decoder.restart()
        tidy.set()
        self.reply(settings)

    def key_add(self, b):
        kid, changed = add_key(b.get("kid", ""), b.get("label", ""), b.get("type"), b.get("key", ""), b.get("replace"))
        if changed:
            decoder.restart()
        self.reply({"kid": kid})

    def key_remove(self, b):
        with lock:
            if keys.pop(str(b.get("kid")), None) is None:
                raise Bad("That key is already gone.")
            save_keys()
        decoder.restart()
        self.reply({"ok": True})

    def save_name(self, b):
        if b.get("type") not in ("radio", "tg", "status"):
            raise Bad("Unknown name type.")
        i, name = number(b.get("id"), 0 if b["type"] == "status" else 1, 0xFFFFFF, "ID", int), str(b.get("name", "")).strip()[:60]
        if name:
            q("INSERT OR REPLACE INTO names VALUES(?,?,?)", b["type"], i, name)
        else:
            q("DELETE FROM names WHERE type=? AND id=?", b["type"], i)
        self.reply({"ok": True})

    def delete_call(self, b):
        i = number(b.get("id"), 1, 2 ** 53, "Call", int)
        for r in q("SELECT wav FROM calls WHERE id=?", i):
            remove_wav(r["wav"])
        q("DELETE FROM calls WHERE id=?", i)
        self.reply({"ok": True})

    def admin(self, b):
        ask_admin(b.get("action"))
        self.reply({"ok": True})

    def probe(self, b):
        """Open the serial ports and ask for a modem. Skips the one already in use."""
        busy = settings["modem_port"] if settings["source"] == "mmdvm" and state.get("modem") else None
        found = []
        for p in mmdvm.ports():
            if busy and os.path.realpath(p) == os.path.realpath(busy):
                found.append({"port": busy, "baud": settings["modem_baud"], "name": state["modem_text"], "in_use": True})
            elif (hit := mmdvm.probe(p)):
                found.append(hit)
        self.reply(found)

    def import_names(self, b):
        """CSV rows of 'id,name', or 'type,id,name' as exported. Other lines are counted and skipped."""
        default = b.get("type") if b.get("type") in ("radio", "tg") else "radio"
        good, skipped = [], 0
        for row in csv.reader(io.StringIO(str(b.get("csv", "")).lstrip("\ufeff"))):
            row = [c.strip() for c in row]
            kind = default
            if row and row[0].lower() in ("radio", "tg", "status"):
                kind, row = row[0].lower(), row[1:]
            if len(row) >= 2 and row[0].isdigit() and int(row[0]) <= 0xFFFFFF and (int(row[0]) or kind == "status") and row[1]:
                good.append((kind, int(row[0]), row[1][:60]))
            elif any(row):
                skipped += 1
        if not good:
            raise Bad("No usable rows. Each line needs an ID, a comma, then a name, such as 4001,Engine 1.")
        with lock:
            db.execute("BEGIN")
            db.executemany("INSERT OR REPLACE INTO names VALUES(?,?,?)", good)
            db.execute("COMMIT")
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
        set_state(alarm=None)
        self.reply({"ok": True})

    def restart(self, _):
        decoder.restart()
        self.reply({"ok": True})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    public = False
    request_queue_size = 32

    def handle_error(self, request, address):
        e = sys.exc_info()[1]
        if not isinstance(e, (OSError, ssl.SSLError)):
            super().handle_error(request, address)


def main():
    if sys.argv[1:] == ["set-password"]:
        pw = sys.stdin.readline().rstrip("\n")
        if len(pw) < 8:
            sys.exit("Use at least 8 characters.")
        return write_private(P("password"), hash_password(pw) + "\n")
    if sys.argv[1:] == ["passkey-link"]:
        if not settings["public_host"]:
            sys.exit("Set up the tunnel first: sudo convwatch tunnel")
        return print(pk.make_link(settings["public_host"]))
    if sys.argv[1:2] == ["passkey-remove"]:
        return pk.remove(sys.argv[2])
    if sys.argv[1:2] == ["set"]:  # used by the command line tool
        new = clean_settings(dict([sys.argv[2].split("=", 1)]))
        return write_private(P("settings.json"), json.dumps(new, indent=1))
    save_keys()
    srv = Server(("0.0.0.0", PORT), Handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(CERT, CERTKEY)
    # The handshake runs in each connection's own thread, so one stalled client cannot block the rest.
    srv.socket = ctx.wrap_socket(srv.socket, server_side=True, do_handshake_on_connect=False)
    try:  # start a fresh journal once every line of the old one has been read
        if os.path.getsize(P("journal.jsonl")) == int(open(P("journal.offset")).read()):
            os.remove(P("journal.jsonl"))
            os.remove(P("journal.offset"))
    except (OSError, ValueError):
        pass
    public = Server(("127.0.0.1", PUBLIC_PORT), Handler)
    public.public = True
    threading.Thread(target=public.serve_forever, daemon=True).start()
    modem.start()
    for fn in (decoder.run, api_loop, journal_loop, audio_loop, cleanup_loop):
        threading.Thread(target=fn, daemon=True).start()

    def quit_(*_):
        threading.Thread(target=srv.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, quit_)
    signal.signal(signal.SIGINT, quit_)
    log(f"ConvWatch on https://0.0.0.0:{PORT}")
    srv.serve_forever()
    decoder.stop()
    time.sleep(1)  # let the last call's row and recording land


if __name__ == "__main__":
    main()
