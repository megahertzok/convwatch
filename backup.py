"""One encrypted file with everything that is hard to type again: settings, keys, names, users, passkeys and alerts.

The passphrase is the only way in. Recordings and the call log are not part of it, they are too big for that.
"""
import base64, hashlib, json, os, secrets, shutil, time, zlib

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from core import Bad, NAME_TYPES, P, db, lock, log, q, read_json, write_private

MAGIC = b"CONVWATCH-BACKUP-1\n"
PARTS = {"settings": ["settings.json"], "keys": ["keys.json", "keyring.json"], "users": ["users.json", "passkeys.json"], "alerts": ["alerts.json", "tones.json", "claude.json", "mqtt.json"], "names": []}
MOST = 40_000_000


def lock_key(phrase, salt):
    return hashlib.scrypt(phrase.encode(), salt=salt, n=2 ** 15, r=8, p=1, maxmem=2 ** 26, dklen=32)


def make(phrase, version):
    phrase = str(phrase)
    if len(phrase) < 12:
        raise Bad("Use a passphrase of at least 12 characters. A few random words work well.")
    with lock:
        d = {"made": int(time.time()), "version": version, "files": {f: read_json(P(f), None) for fs in PARTS.values() for f in fs},
             "names": {t: q(f"SELECT type,id,name FROM {t}") for t in sorted(set(NAME_TYPES.values()))}}
        try:
            d["logo"] = base64.b64encode(open(P("logo"), "rb").read()).decode()
        except FileNotFoundError:
            d["logo"] = ""
    salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
    return MAGIC + salt + nonce + AESGCM(lock_key(phrase, salt)).encrypt(nonce, zlib.compress(json.dumps(d).encode(), 9), MAGIC)


def read(file, phrase):
    try:
        raw = base64.b64decode(str(file), validate=True)
    except ValueError:
        raw = b""
    if not raw.startswith(MAGIC):
        raise Bad("That is not a ConvWatch backup, or a newer version made it. Update ConvWatch and try again.")
    n = len(MAGIC)
    try:
        packed = AESGCM(lock_key(str(phrase), raw[n:n + 16])).decrypt(raw[n + 16:n + 28], raw[n + 28:], MAGIC)
    except (InvalidTag, ValueError):
        raise Bad("Wrong passphrase, or the file is damaged.")
    z = zlib.decompressobj()
    text = z.decompress(packed, MOST)
    if z.unconsumed_tail:
        raise Bad("That backup is too large.")
    return json.loads(text)


def keys_in(f, count):
    ring = f.get("keyring.json") or {}
    if ring.get("mode") == "locked":
        return count(ring["names"], "key") + ", locked with their own passphrase"
    if ring.get("mode") == "memory":
        return count(ring["names"], "key name") + ". The keys themselves were kept in memory only"
    return count(f.get("keys.json"), "key")


def about(d):
    f, count = d["files"], lambda x, w: f"{len(x or [])} {w}{'' if len(x or []) == 1 else 's'}"
    s, u = f.get("settings.json") or {}, f.get("users.json") or {}
    return {"made": d["made"], "version": d["version"], "parts": {
        "settings": f"{count(s.get('channels'), 'channel')}, {count(s.get('receivers'), 'receiver')}, watch rules and appearance", "keys": keys_in(f, count),
        "names": count([r for x in d["names"].values() for r in x], "name"), "users": f"{count(u.get('users'), 'user')}, {count(f.get('passkeys.json'), 'passkey')} and the roles",
        "alerts": count(f.get("alerts.json"), "alert destination") + (" and the Claude settings" if f.get("claude.json") else "") + (" and MQTT" if f.get("mqtt.json") else "")}}


def check(d, parts):
    parts = [p for p in PARTS if p in (parts or [])]
    if not parts:
        raise Bad("Choose at least one thing to restore.")
    if "users" in parts and not any(u["role"] == "admin" and not u["off"] for u in (d["files"].get("users.json") or {}).get("users", [])):
        raise Bad("That backup has no administrator in it, so restoring its users would lock everyone out.")
    return parts


def apply(d, parts):
    """Runs as the very last thing before a restart, when nothing else can write these files any more."""
    old = P("before-restore")
    shutil.rmtree(old, ignore_errors=True)
    os.mkdir(old, 0o700)
    for part in parts:
        for f in PARTS[part]:
            if os.path.exists(P(f)):
                shutil.copy2(P(f), old)
            if d["files"].get(f) is not None:
                write_private(P(f), json.dumps(d["files"][f], indent=1))
    if "settings" in parts:
        if d.get("logo"):
            with open(P("logo"), "wb") as f:
                f.write(base64.b64decode(d["logo"]))
        elif os.path.exists(P("logo")):
            os.remove(P("logo"))
    if "names" in parts:
        with lock:
            db.execute("BEGIN")
            for t in sorted(set(NAME_TYPES.values())):
                db.execute(f"DELETE FROM {t}")
                db.executemany(f"INSERT OR REPLACE INTO {t}(type,id,name) VALUES(?,?,?)", [(r["type"], r["id"], r["name"]) for r in d["names"].get(t, [])])
            db.execute("COMMIT")
    log("restored:", ", ".join(parts))
