"""Shared pieces: where things live, settings, encryption keys, the database, and the live fan-out."""
import array, base64, csv, io, json, os, queue, re, secrets, sqlite3, sys, tempfile, threading, wave

from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

import ekc, keyring

import mmdvm, signaling

DATA = os.environ.get("CONVWATCH_DATA", "/var/lib/convwatch")
os.umask(0o077)
REC = os.path.join(DATA, "recordings")
os.makedirs(REC, exist_ok=True)
P = lambda name: os.path.join(DATA, name)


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


def number(v, lo, hi, what, kind=float):
    try:
        n = kind(v)
    except (TypeError, ValueError):
        raise Bad(f"{what} must be a number.")
    if not lo <= n <= hi:
        raise Bad(f"{what} must be between {lo} and {hi}.")
    return n


# ---------------------------------------------------------------- settings
lock = threading.RLock()
DEFAULTS = {
    "audio_days": 30, "max_gb": 8, "log_days": 365, "signal_days": 30, "auto_update": False, "public_host": "",
    "department": "", "accent": "green", "color": "#2f7fd1", "tint": "", "theme": "system",
    "channels": [], "receivers": [], "next_channel": 1, "scan_hang": 1.5, "scan_priority": 0, "scan_ok": "",
    "watch": {}, "speech_model": "base", "speech_words": "", "report_day": 0, "report_hour": 8, "keywords": [], "remind_hours": 4,
}
CHANNEL = {"id": 0, "name": "", "frequency_mhz": None, "enabled": True, "paused": 0, "priority": False, "receiver": 1,
           "mode": "p25", "nac": "", "color_code": "", "slot": "both", "bp_key": "", "tone": "", "squelch": "auto",
           "squelch_margin": 0, "squelch_level": -60, "analog_width": "wide", "modulation": "c4fm"}
RECEIVER = {"id": 1, "source": "rtl", "device": "0", "gain": 0, "ppm": 0, "auto_ppm": False, "bias_tee": False,
            "modem_port": "", "modem_baud": 115200, "modem_offset": 0, "modem_level": 50, "modem_invert": False}
MAX_CHANNELS, MAX_RECEIVERS = 12, 4


def upgrade(s):
    """Settings from before several channels were possible described exactly one."""
    if "channels" in s or not s:
        return s
    s = dict(s)
    s["receivers"] = [{**RECEIVER, **{k: s[k] for k in RECEIVER if k in s and k != "id"}}]
    if s.get("frequency_mhz"):
        s["channels"] = [{**CHANNEL, **{k: s[k] for k in CHANNEL if k in s}, "id": 1, "name": s.get("name") or "P25 Repeater"}]
        s["next_channel"] = 2
    return s


settings = {**DEFAULTS, **{k: v for k, v in upgrade(read_json(P("settings.json"), {})).items() if k in DEFAULTS}}
settings["channels"] = [{**CHANNEL, **c} for c in settings["channels"]]
settings["receivers"] = [{**RECEIVER, **r} for r in settings["receivers"]] or [dict(RECEIVER)]


def store_settings(new):
    """Everyone holds the same dict, so it is changed in place."""
    with lock:
        write_private(P("settings.json"), json.dumps(new, indent=1))
        settings.update(new)


# The tones and codes the decoder knows. Motorola calls CTCSS "PL" and DCS "DPL".
PL_TONES = """67.0 69.3 71.9 74.4 77.0 79.7 82.5 85.4 88.5 91.5 94.8 97.4 100.0 103.5 107.2 110.9 114.8 118.8
123.0 127.3 131.8 136.5 141.3 146.2 150.0 151.4 156.7 159.8 162.2 165.5 167.9 171.3 173.8 177.3
179.9 183.5 186.2 189.9 192.8 196.6 199.5 203.5 206.5 210.7 218.1 225.7 229.1 233.6 241.8 250.3
254.1""".split()
DPL_CODES = """023 025 026 031 032 036 043 047 051 053 054 065 071 072 073 074 114 115 116 122 125 131 132 134 143
145 152 155 156 162 165 172 174 205 212 223 225 226 243 244 245 246 251 252 255 261 263 265 266 271
274 306 311 315 325 331 332 343 346 351 356 364 365 371 411 412 413 423 431 432 445 446 452 454 455
462 464 465 466 503 506 516 523 526 532 546 565 606 612 624 627 631 632 654 662 664 703 712 723 731
732 734 743 754""".split()


def clean_tone(text):
    """'754', 'DPL 754', 'D754N', 'PL 100' or '100.0' to what the decoder expects: D754N or 100.0."""
    t = re.sub(r"[\s-]|HZ", "", str(text).upper())
    if not t:
        return ""
    word, t = re.match(r"(CTCSS|DCS|DPL|PL|D)?(.*)", t).groups()
    m = re.fullmatch(r"([0-7]{3})([NI]?)", t)
    if m and (word in ("DCS", "DPL", "D") or m[2] or not word and m[1] in DPL_CODES and float(t) > 260):
        if m[1] not in DPL_CODES:
            raise Bad(f"DPL {m[1]} is not a code radios use.")
        return f"D{m[1]}{m[2] or 'N'}"
    if word in (None, "PL", "CTCSS") and re.fullmatch(r"\d{2,3}(\.\d)?", t):
        if f"{float(t):.1f}" in PL_TONES:
            return f"{float(t):.1f}"
        raise Bad(f"PL {t} is not a tone radios use. The closest is {min(PL_TONES, key=lambda x: abs(float(x) - float(t)))}.")
    raise Bad("Enter a PL tone such as 100.0, or a DPL code such as DPL 754.")


MODES = ("p25", "dmr", "both", "p25a", "dmra", "analog", "am")
MIXED = {"p25a": "p25", "dmra": "dmr"}  # digital and analog on one frequency: the digital half of each


def hears(c, kind):
    """Whether a channel listens for this kind of traffic: p25, dmr, analog (FM, with tones and MDC) or am."""
    return kind in {"both": ("p25", "dmr"), "p25a": ("p25", "analog"), "dmra": ("dmr", "analog")}.get(c["mode"], (c["mode"],))


def airband(mhz):
    """The frequency behind what pilots and charts call a channel. 120.02 is short for 120.025, and 118.010 is a name for
    118.00833, one of the three 8.33 kHz channels in a 25 kHz one. Anything else is taken as typed."""
    khz = round(mhz * 1000)
    if not (117.975 <= mhz < 137 or 225 <= mhz < 400) or abs(mhz * 1000 - khz) > .01:
        return mhz
    base, step = khz - khz % 25, khz % 25
    if step == 20:
        return (base + 25) / 1000
    return round((base + {5: 0, 10: 25 / 3, 15: 50 / 3}[step]) / 1000, 6) if mhz < 137 and step in (5, 10, 15) else mhz


def clean_channel(c):
    s = {**CHANNEL, **{k: v for k, v in c.items() if k in CHANNEL}}
    s["name"] = str(s["name"]).strip()[:60]
    s["frequency_mhz"] = round(number(s["frequency_mhz"], 24, 1766, "Frequency (MHz)"), 6)
    if s["mode"] == "am":
        s["frequency_mhz"] = airband(s["frequency_mhz"])
    s["name"] = s["name"] or f"{s['frequency_mhz']:.4f}"
    s["enabled"], s["priority"] = bool(s["enabled"]), bool(s["priority"])
    s["paused"] = number(s["paused"], -1, 2 ** 40, "Pause", int)  # -1 until resumed, else the time it ends
    s["receiver"] = number(s["receiver"], 1, 99, "Receiver", int)
    s["nac"] = str(s["nac"]).strip().upper().removeprefix("0X")
    if s["nac"] in ("F7E", "F7F"):  # the P25 codes that mean "any NAC"
        s["nac"] = ""
    if s["nac"] and not (re.fullmatch(r"[0-9A-F]{1,3}", s["nac"]) and 0 < int(s["nac"], 16) < 0xFFF):
        raise Bad("NAC must be hex, 001 to FFE. Leave it blank to accept any.")
    if s["mode"] not in MODES:
        raise Bad("Unknown channel type.")
    s["color_code"] = str(s["color_code"]).strip()
    if s["color_code"]:
        s["color_code"] = str(number(s["color_code"], 0, 15, "Color code", int))
    s["bp_key"] = "" if s["bp_key"] in (None, "") else str(number(str(s["bp_key"]).strip(), 1, 255, "Basic privacy key", int))
    if s["slot"] not in ("both", "1", "2") or s["squelch"] not in ("auto", "noise", "level") or \
            s["analog_width"] not in ("wide", "narrow"):
        raise Bad("Unknown channel option.")
    s["squelch_margin"] = number(s["squelch_margin"], 0, 30, "Squelch margin (dB)", int)
    s["squelch_level"] = number(s["squelch_level"], -100, -5, "Squelch level (dB)", int)
    if s["mode"] == "am" and s["squelch"] == "noise":
        s["squelch"] = "auto"  # AM has no quieting to go by
    if 0 < s["squelch_margin"] < 3:
        raise Bad("Squelch margin must be 3 to 30 dB, or 0 for the default.")
    s["tone"] = clean_tone(s["tone"])
    if s["modulation"] not in ("c4fm", "cqpsk", "auto"):
        raise Bad("Unknown modulation.")
    return s


def clean_receiver(r):
    s = {**RECEIVER, **{k: v for k, v in r.items() if k in RECEIVER}}
    if s["source"] not in ("rtl", "mmdvm"):
        raise Bad("Unknown receiver type.")
    s["device"] = str(s["device"]).strip() or "0"
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,32}", s["device"]):
        raise Bad("Dongle must be an index such as 0, or its serial number.")
    s["gain"] = number(s["gain"], 0, 49, "Gain", int)
    s["ppm"] = number(s["ppm"], -200, 200, "PPM", int)
    for k in ("bias_tee", "auto_ppm", "modem_invert"):
        s[k] = bool(s[k])
    s["modem_port"] = str(s["modem_port"]).strip()
    if s["source"] == "mmdvm" and not re.fullmatch(r"/dev/[A-Za-z0-9._:/+-]{1,150}", s["modem_port"]):
        raise Bad("Choose the modem's serial port, such as /dev/ttyACM0.")
    s["modem_baud"] = number(s["modem_baud"], 1, 10 ** 7, "Modem speed", int)
    if s["modem_baud"] not in mmdvm.BAUDS:
        raise Bad("Modem speed must be 115200, 230400 or 460800.")
    s["modem_offset"] = number(s["modem_offset"], -10000, 10000, "Receive offset (Hz)", int)
    s["modem_level"] = number(s["modem_level"], 1, 100, "Receive level (%)", int)
    return s


def clean_settings(new):
    """Everything except channels and receivers, which are saved one at a time."""
    s = dict(settings)
    s.update({k: v for k, v in new.items() if k in DEFAULTS and k not in ("channels", "receivers", "next_channel", "scan_ok", "watch")})
    s["auto_update"] = bool(s["auto_update"])
    s["department"] = str(s["department"]).strip()[:60]
    for k in ("color", "tint"):
        s[k] = str(s[k]).strip().lower()
        if not re.fullmatch(r"#[0-9a-f]{6}", s[k]) and (s[k] or k == "color"):
            raise Bad("A color is # and six hex digits, such as #2f7fd1.")
    if s["accent"] not in ("green", "teal", "blue", "indigo", "violet", "pink", "custom") or \
            s["theme"] not in ("system", "dark", "light"):
        raise Bad("Unknown color choice.")
    s["public_host"] = re.sub(r"^https?://|/.*$", "", str(s["public_host"]).strip().lower())
    if s["public_host"] and not re.fullmatch(r"(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}", s["public_host"]):
        raise Bad("Public address must be a full hostname, such as p25.example.com.")
    s["audio_days"] = number(s["audio_days"], 0, 3650, "Audio days", int)
    s["log_days"] = number(s["log_days"], 0, 3650, "Call log days", int)
    s["signal_days"] = number(s["signal_days"], 1, 3650, "Signaling log days", int)
    s["scan_hang"] = number(s["scan_hang"], 0.5, 10, "Wait after a call (seconds)")
    s["scan_priority"] = number(s["scan_priority"], 0, 30, "Priority check (seconds)")
    if s["log_days"] and (not s["audio_days"] or s["audio_days"] > s["log_days"]):
        raise Bad("The call log must be kept at least as long as the audio, or the audio has nothing to list it.")
    s["max_gb"] = number(s["max_gb"], 0.1, 4000, "Storage limit (GB)")
    if s["speech_model"] not in ("tiny", "base", "small"):
        raise Bad("Unknown speech model.")
    s["speech_words"] = re.sub(r"\s+", " ", str(s["speech_words"])).strip()[:300]
    s["keywords"] = list(dict.fromkeys(w for x in s["keywords"][:200] if (w := re.sub(r"\s+", " ", str(x)).strip()[:60]) and re.search(r"\w", w))) if isinstance(s["keywords"], list) else []
    s["report_day"] = number(s["report_day"], 0, 6, "Day", int)
    s["report_hour"] = number(s["report_hour"], 0, 23, "Hour", int)
    s["remind_hours"] = number(s["remind_hours"], 0, 168, "Hours between reminders", int)
    return s


# ---------------------------------------------------------------- keys
ring = keyring.Ring(DATA, write_private, read_json)
keys = ring.load()  # {"0001": {"label": str, "type": str, "key": hex, or "" while it is locked or gone}}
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
    return bool(k and k["key"]) and k.get("type", "aes256") == TYPE_OF.get(alg)


def clean_hex(material):
    return re.sub(r"[\s:,-]", "", str(material)).lower().removeprefix("0x")


def check_key(kid, kind, hexkey, others):
    """Raise unless this key can join the others in the decoder's keyring."""
    if kind not in KEY_TYPES:
        raise Bad("Choose a key type.")
    title, digits, _ = KEY_TYPES[kind]
    if not re.fullmatch(r"[0-9a-f]*", hexkey):
        raise Bad("Keys use only the digits 0 to 9 and the letters A to F.")
    if len(hexkey) != digits:
        raise Bad(f"{'An' if title[0] == 'A' else 'A'} {title} key is {digits} hex digits. That was {len(hexkey)}.")
    for other, v in others.items():
        if key_cells(int(other, 16), v.get("type", "aes256")) & key_cells(kid, kind):
            raise Bad(f"Key ID {kid:04X} clashes with {other} inside the decoder, which cannot hold both. Remove one of them.")


def add_key(kid_text, label, kind, material, replace):
    kid_text = str(kid_text).strip().upper().removeprefix("0X")
    if not re.fullmatch(r"[0-9A-F]{1,4}", kid_text):
        raise Bad("Key ID must be 0000 to FFFF hex (0 to 65535 decimal).")
    kid, label = int(kid_text, 16), str(label).strip()[:60]
    name = f"{kid:04X}"
    with lock:
        unlocked()
        if replace is not None and replace not in keys:
            raise Bad("That key was removed. Add it again.")
        if name in keys and name != replace:
            raise Bad(f"Key ID {name} is already in the list. Edit that one instead.")
        hexkey = clean_hex(material)
        if replace is not None and not hexkey:  # editing the name or ID only
            hexkey, kind = keys[replace]["key"], keys[replace].get("type", "aes256")
        if hexkey or replace is None or keys[replace]["key"]:  # one that is gone from memory can still be renamed
            check_key(kid, kind, hexkey, {k: v for k, v in keys.items() if k != replace})
        old = keys.pop(replace, None) if replace is not None else None
        keys[name] = {"label": label, "type": kind, "key": hexkey}
        save_keys()
    return name, not old or old["key"] != hexkey or replace != name


KEY_WORDS = {"AES": "aes256", "AES256": "aes256", "DES": "des", "DESOFB": "des", "DESXL": "des", "ADP": "adp", "ARC4": "adp", "RC4": "adp"}
SPREADSHEET = "Format the column as Text in the spreadsheet, then enter it again."


def csv_key(row):
    """One line of an import file to (kid, label, kind, key)."""
    get = lambda *names: next((row[n] for n in names if row.get(n)), "")
    hexid, decid = get("keyidhex", "kidhex").upper().removeprefix("0X"), get("keyiddecimal", "keyiddec", "kiddecimal", "kiddec")
    if not hexid and not decid:
        raise Bad("No key ID.")
    if re.search(r"\dE\+\d", hexid) or re.search(r"[eE.]", decid):
        raise Bad("The spreadsheet changed this key ID. " + SPREADSHEET)
    if hexid and not re.fullmatch(r"[0-9A-F]{1,4}", hexid) or decid and not (decid.isdigit() and len(decid) < 9 and int(decid) <= 0xFFFF):
        raise Bad("Key ID must be 0000 to FFFF hex, or 0 to 65535 decimal.")
    kid = int(hexid, 16) if hexid else int(decid)
    if hexid and decid and kid != int(decid):
        raise Bad(f"Hex {hexid} is decimal {kid}, but the decimal column says {decid}.")
    raw = get("key", "keyvalue", "keydata")
    if not raw:
        raise Bad("No key.")
    if re.search(r"\d[eE]\+\d", raw):
        raise Bad("The spreadsheet turned this key into a rounded number, so it is lost. " + SPREADSHEET)
    key, word = clean_hex(raw), re.sub(r"[^A-Z0-9]", "", get("type", "algorithm").upper())
    kind = KEY_WORDS.get(word) if word else next((k for k, t in KEY_TYPES.items() if t[1] == len(key)), "")
    if word and not kind:
        raise Bad("Type must be AES-256, DES-OFB, DES-XL or ADP.")
    if not kind:
        raise Bad(f"A key is 64, 16 or 10 hex digits. That was {len(key)}.")
    if len(key) < KEY_TYPES[kind][1] and key.isdigit():
        raise Bad(f"{len(key)} digits is too short. If a spreadsheet dropped leading zeros: " + SPREADSHEET)
    return kid, get("name", "label", "alias")[:60], kind, key


def import_keys(text, save):
    """Check a whole file, and save its good lines if asked. The answer never contains key material."""
    lines = [(n, x) for n, x in enumerate(str(text).lstrip("\ufeff").splitlines(), 1) if x.strip(" ,;\t\"") and not x.lstrip("\" ").startswith("#")]
    if not lines:
        raise Bad("That file has no lines to import. Start from the sample file.")
    mark = max(",;\t", key=lines[0][1].count)
    cells = lambda x: [c.strip() for c in next(csv.reader([x], delimiter=mark))]
    head = [re.sub(r"[^a-z0-9]", "", c.lower()) for c in cells(lines[0][1])]
    if not {"key", "keyvalue", "keydata"} & set(head) or not any(h.startswith(("keyid", "kid")) for h in head):
        raise Bad("The first line must name the columns, such as name,key_id_hex,key_id_decimal,type,key. Start from the sample file.")
    return take_keys([(n, dict(zip(head, cells(x)))) for n, x in lines[1:]], csv_key, save)


def ekc_key(k):
    """One key of a container to (kid, label, kind, key)."""
    if k["kek"]:
        raise Bad("Only protects other keys while they are sent to radios. ConvWatch has no use for it.")
    if not 0 <= k["kid"] <= 0xFFFF:
        raise Bad("No key ID.")
    if k["alg"] not in ekc.KINDS:
        raise Bad(f"ConvWatch cannot use this type of key (algorithm {k['alg']:02X}).")
    return k["kid"], k["name"][:60], ekc.KINDS[k["alg"]], clean_hex(k["key"])


def import_ekc(file, password, save):
    """The same for a key container. Its password is only used here and not kept."""
    try:
        found = ekc.read(base64.b64decode(str(file), validate=True), str(password))
    except ValueError:
        raise Bad("That file did not arrive in one piece. Try again.")
    except ekc.Unreadable as e:
        raise Bad(str(e))
    if not found:
        raise Bad("There are no keys in that container.")
    return take_keys(list(enumerate(found, 1)), ekc_key, save)


def take_keys(rows, reader, save):
    out, seen = [], {}
    with lock:
        unlocked()
        new = dict(keys)
        for n, row in rows:
            r = {"line": n, "name": (row.get("name") or row.get("label") or "")[:60], "kid": "", "type": "", "result": "error", "why": ""}
            out.append(r)
            if r["name"].upper().startswith("EXAMPLE") and reader is csv_key:
                r["result"] = "example"
                continue
            try:
                kid, label, kind, key = reader(row)
                name = f"{kid:04X}"
                r.update(kid=name, type=kind)
                if name in seen:
                    raise Bad(f"{'Line' if reader is csv_key else 'Key'} {seen[name]} already has this key ID.")
                check_key(kid, kind, key, {k: v for k, v in new.items() if k != name})
            except Bad as e:
                r["why"] = str(e)
                continue
            seen[name] = n
            old = new.get(name)
            label = label or (old["label"] if old else "")
            new[name] = {"label": label, "type": kind, "key": key}
            r["result"] = "new" if not old or not old["key"] else "same" if old == new[name] else "renamed" if old["key"] == key and old.get("type", "aes256") == kind else "replaced"
            r["was"] = old["label"] if old else ""
        fresh = any(r["result"] in ("new", "replaced") for r in out)
        if save and new != keys:
            keys.clear()
            keys.update(new)
            save_keys()
    return out, fresh


def key_list():
    heard = {x["kid"]: x for x in q("SELECT kid, COUNT(*) AS calls, MAX(start) AS last FROM calls WHERE enc GROUP BY kid")}
    with lock:
        return [{"kid": k, "label": v["label"], "type": v.get("type", "aes256"), "have": bool(v["key"]),
                 "calls": heard.get(int(k, 16), {}).get("calls", 0), "last": heard.get(int(k, 16), {}).get("last")}
                for k, v in sorted(keys.items())]


def save_keys():
    ring.save(keys)


def keys_state():
    """How keys are kept, for the web page. Never a key."""
    return {"mode": ring.mode, "locked": ring.locked, "empty": sum(not v["key"] for v in keys.values()), "swap": ring.mode != "open" and ring.swap(),
            "loose": len(read_json(P("keys.json"), {})) if ring.locked else 0,
            "sealed": q("SELECT COUNT(*) AS n FROM calls WHERE sealed")[0]["n"], "unsealed": q("SELECT COUNT(*) AS n FROM calls WHERE enc AND wav IS NOT NULL AND NOT sealed")[0]["n"] if ring.strict else 0}


def unlocked():
    if ring.locked:
        raise Bad("Unlock the keys first.")


# ---------------------------------------------------------------- database
db = sqlite3.connect(P("calls.db"), check_same_thread=False, isolation_level=None)
db.row_factory = sqlite3.Row
db.create_function("clear", 1, ring.clear)  # reads a text whether it is sealed or not; nothing while the keys are locked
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
-- Kept apart from "names" so an older version can still read that table after a rollback.
CREATE TABLE IF NOT EXISTS names2(type TEXT, id INTEGER, name TEXT, PRIMARY KEY(type, id));
-- Raw signaling. Nothing here is a call.
CREATE TABLE IF NOT EXISTS frames(
  id INTEGER PRIMARY KEY, at REAL, last REAL, times INTEGER DEFAULT 1, chan INTEGER, kind TEXT, op INTEGER, mfid INTEGER,
  nac INTEGER, crc INTEGER DEFAULT 1, src INTEGER DEFAULT 0, tgt INTEGER DEFAULT 0, to_radio INTEGER DEFAULT 0,
  sig TEXT, title TEXT, raw TEXT, call_id INTEGER);
CREATE INDEX IF NOT EXISTS frames_at ON frames(at);
-- Radio IDs someone took off the list. Calls up to "until" no longer put them on it.
CREATE TABLE IF NOT EXISTS dropped(type TEXT, id INTEGER, until INTEGER, PRIMARY KEY(type, id));
-- Every position a radio sent. A call keeps only its newest one, so a trail is made from these.
CREATE TABLE IF NOT EXISTS places(id INTEGER PRIMARY KEY, at INTEGER, chan INTEGER, src INTEGER, lat REAL, lon REAL, call_id INTEGER);
CREATE INDEX IF NOT EXISTS places_call ON places(call_id);
CREATE INDEX IF NOT EXISTS places_src ON places(src, at);
CREATE TRIGGER IF NOT EXISTS places_gone AFTER DELETE ON calls BEGIN DELETE FROM places WHERE call_id=old.id; END;
-- What was said. A row without text is waiting its turn.
CREATE TABLE IF NOT EXISTS texts(call_id INTEGER PRIMARY KEY, at INTEGER, text TEXT, words TEXT);
""")
for column in ("proto TEXT DEFAULT 'P25'", "slot INTEGER", "cc INTEGER", "tone TEXT",  # added after the first release
               "to_radio INTEGER DEFAULT 0", "sig TEXT", "status INTEGER", "times INTEGER DEFAULT 1", "lat REAL", "lon REAL", "chan INTEGER DEFAULT 1",
               "flags TEXT DEFAULT ''", "keep INTEGER DEFAULT 0", "errs REAL", "morse TEXT", "clean INTEGER", "sealed INTEGER DEFAULT 0"):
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
if "back" not in {r["name"] for r in db.execute("PRAGMA table_info(texts)")}:
    db.execute("ALTER TABLE texts ADD COLUMN back INTEGER DEFAULT 0")  # 1 for recordings from before transcripts were on
# "morse" is what a recording says in Morse code: NULL until someone looked, "" if nothing.
# "sealed" is 1 for a recording that is encrypted on the disk, and 2 if that was done with a key that is gone.
db.execute("CREATE INDEX IF NOT EXISTS calls_sealed ON calls(sealed) WHERE sealed")
db.execute("CREATE INDEX IF NOT EXISTS calls_unsealed ON calls(id) WHERE enc AND wav IS NOT NULL AND NOT sealed")
db.execute("CREATE INDEX IF NOT EXISTS calls_place ON calls(start) WHERE lat IS NOT NULL")


def q(sql, *args):
    with lock:
        return [dict(r) for r in db.execute(sql, args).fetchall()]


if "slot" not in {r["name"] for r in db.execute("PRAGMA table_info(frames)")}:
    db.execute("ALTER TABLE frames ADD COLUMN slot INTEGER")


def move_unrecognized():
    """Unrecognized signaling used to sit among the calls as text. Move it to its own log, decoded where that is now possible."""
    for r in q("SELECT * FROM calls WHERE kind='signal' AND sig='other'"):
        m = re.fullmatch(r"Unrecognized signaling ([0-9A-F]{2}), maker ([0-9A-F]{2}), data ([0-9A-F]{16})", r["detail"] or "")
        with lock:
            if m:  # only these 8 bytes were stored: the block's flag bits and CRC were not, but it had passed its CRC
                op, mfid, data = int(m[1], 16), int(m[2], 16), bytes.fromhex(m[3])
                d = signaling.describe_tsbk(op, mfid, data)
                db.execute("INSERT INTO frames(at,last,times,chan,kind,op,mfid,nac,src,tgt,to_radio,sig,title,raw) "
                           "VALUES(?,?,?,?,'TSBK',?,?,?,?,?,?,?,?,?)",
                           (r["start"], r["end"], r["times"], r["chan"], op, mfid, r["nac"], d["src"], d["tgt"], int(d["to_radio"]),
                            d["sig"], d["title"], m[3]))
            db.execute("DELETE FROM calls WHERE id=?", (r["id"],))


move_unrecognized()


def decode_again():
    """Signaling logged before ConvWatch knew it. The raw bytes were kept, so it can be read now."""
    size = {"CSBK": 20, "TSBK": 24, "LC": 18}
    for r in q("SELECT id,kind,raw,slot FROM frames WHERE kind IN ('CSBK','TSBK','LC') AND sig='other' AND crc"):
        if re.fullmatch(r"[0-9A-F]{%d}" % size[r["kind"]], r["raw"] or ""):
            d = signaling.decode(f"CW-CSBK {r['slot'] or 1} {r['raw']}" if r["kind"] == "CSBK" else f"CW-{r['kind']} {r['raw']}")
            if d and d["sig"] != "other":
                q("UPDATE frames SET sig=?,title=?,src=?,tgt=?,to_radio=? WHERE id=?", d["sig"], d["title"], d["src"], d["tgt"], int(d["to_radio"]), r["id"])


decode_again()


def forget_packets():
    """Data packets used to be logged whole. Keys sent over the air could be in there, so only their headers stay."""
    rows = [(signaling.kept(bytes.fromhex(r["raw"])).hex().upper(), r["id"]) for r in q("SELECT id,raw FROM frames WHERE kind='PDU' AND length(raw)>24")
            if re.fullmatch(r"([0-9A-F]{2})+", r["raw"])]
    rows = [x for x in rows if len(x[0]) == 24]
    if rows:
        with lock:
            db.execute("PRAGMA secure_delete=ON").fetchall()  # the old bytes are overwritten, not only let go
            db.execute("BEGIN")
            db.executemany("UPDATE frames SET raw=? WHERE id=?", rows)
            db.execute("COMMIT")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchall()


forget_packets()

# ---------------------------------------------------------------- recordings
def rec_path(name):
    if not re.fullmatch(r"(\d{1,4}/)?[^/]+\.wav", name or ""):  # channels after the first have their own numbered folder
        return None
    p = os.path.join(REC, name)
    return p if os.path.isfile(p) else None


def clean_path(name):
    """Where the copy with the noise turned down goes, for a name that rec_path accepted. It may not exist."""
    return os.path.join(P("clean"), name)


def drop_clean(name):
    try:
        os.remove(clean_path(name))
    except FileNotFoundError:
        pass


class Locked(Bad):
    """Someone has to unlock the keys first."""


def sound(path):
    """The bytes of a recording, opened if it is sealed."""
    with open(path, "rb") as f:
        data = f.read()
    try:
        return ring.unseal(data)
    except keyring.Shut:
        raise Locked("The recordings of encrypted calls are locked. An administrator has to unlock the encryption keys." if ring.locked else "This recording was locked with a key that is gone.")


def hide(text, enc):
    """How a text about a call goes into the database."""
    return ring.hide(text) if enc and ring.strict else text


class Scratch:
    """A temporary file for a download with encrypted calls in it. What reaches the disk is scrambled with a key that is never written."""

    def __init__(self, folder):
        self.f, self.key, self.at = tempfile.TemporaryFile(dir=folder), secrets.token_bytes(32), 0

    def mix(self, data):
        block, skip = divmod(self.at, 16)
        c = Cipher(algorithms.AES(self.key), modes.CTR(block.to_bytes(16, "big"))).encryptor()
        c.update(bytes(skip))
        return c.update(data)

    def write(self, data):
        data = bytes(data)
        self.f.seek(self.at)
        self.f.write(self.mix(data))
        self.at += len(data)
        return len(data)

    def read(self, n=-1):
        self.f.seek(self.at)
        out = self.mix(self.f.read(n))
        self.at += len(out)
        return out

    def seek(self, to, whence=0):
        self.at = to + (0 if whence == 0 else self.at if whence == 1 else self.f.seek(0, 2))
        return self.at

    def tell(self):
        return self.at

    def seekable(self):
        return True

    def flush(self):
        self.f.flush()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.f.close()


def scratch():
    return Scratch(DATA) if ring.strict else tempfile.TemporaryFile(dir=DATA)


def plain_audio(path):
    """A recording as 8 kHz mono 16-bit samples, whatever the decoder wrote."""
    try:
        with wave.open(io.BytesIO(sound(path)), "rb") as f:
            width, channels, rate, data = f.getsampwidth(), f.getnchannels(), f.getframerate(), f.readframes(f.getnframes())
    except (wave.Error, EOFError, OSError):
        return b""
    if width != 2:
        return b""
    step = max(1, rate // 8000) * channels
    if step == 1:
        return data
    x = array.array("h", data[:len(data) // 2 * 2])
    return array.array("h", (sum(x[i:i + step]) // step for i in range(0, len(x) - step + 1, step))).tobytes()


NAME_TYPES = {"radio": "names", "tg": "names", "status": "names", "mdc": "names2", "tones": "names2"}


def names():
    out = {t: {} for t in NAME_TYPES}
    for r in q("SELECT * FROM names UNION ALL SELECT * FROM names2"):
        if r["type"] in out:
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


live, audio = Hub(100), Hub(200)
