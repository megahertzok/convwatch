"""Transcripts made by another computer in the house. This is what the Pi keeps about it: who may fetch recordings, and
whether it has been heard from lately. helper.py is the program that runs over there."""
import hashlib, hmac, secrets, time

from core import P, read_json, write_private

FILE, GONE = P("helper.json"), 90  # seconds of silence before the helper counts as offline
conf = {"token": "", "fallback": True, **read_json(FILE, {})}
seen = {"at": time.time() if conf["token"] else 0, "name": ""}  # after a restart, give it a moment to come back

digest = lambda token: hashlib.sha256(token.encode()).hexdigest()
save = lambda: write_private(FILE, __import__("json").dumps(conf))


def pair():
    """A new secret for one helper. Any earlier one stops working. Only its hash is kept."""
    token = secrets.token_urlsafe(32)
    conf["token"] = digest(token)
    seen.update(at=0, name="")
    save()
    return token


def forget():
    conf["token"] = ""
    seen.update(at=0, name="")
    save()


def set_fallback(on):
    conf["fallback"] = bool(on)
    save()


def check(header):
    kind, _, token = str(header or "").partition(" ")
    return bool(conf["token"]) and kind == "Bearer" and hmac.compare_digest(digest(token), conf["token"])


def heard(name):
    seen.update(at=time.time(), name=str(name or "")[:60])


def online():
    return bool(conf["token"]) and time.time() - seen["at"] < GONE


def takes_over():
    """Whether this computer should leave the waiting transcripts alone."""
    return bool(conf["token"]) and (online() or not conf["fallback"])


def shown():
    return {"paired": bool(conf["token"]), "online": online() and bool(seen["name"]), "name": seen["name"], "fallback": conf["fallback"],
            "ago": round(time.time() - seen["at"]) if seen["name"] else None}
