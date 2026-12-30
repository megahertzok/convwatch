"""What needs a person: one list for the banner on every page, and the messages about it, repeated until someone has acted."""
import time

import alerts, health, vault
from core import keys, live, lock, log, q, ring, settings

since = {}  # what is wrong -> when it began
told = {}   # what is wrong -> when the last message about it went out


def missed(start):
    """Encrypted calls since then that would have been heard with the keys of this computer."""
    ids = [int(k, 16) for k, v in keys.items() if not v["key"]]
    return q(f"SELECT COUNT(*) AS n FROM calls WHERE start>=? AND enc AND wav IS NULL AND kind NOT IN ('signal','data','control') AND kid IN ({','.join('?' * len(ids))})", int(start), *ids)[0]["n"]


def find():
    out = []
    empty = sum(not v["key"] for v in keys.values())
    if ring.locked:
        n = missed(since.get("locked", time.time()))
        out.append({"what": "locked", "title": "The encryption keys are locked", "button": "Unlock", "page": "keys",
                    "text": "Encrypted calls are not heard or recorded, and their saved recordings cannot be played, until an administrator enters the passphrase." + (f" {n} encrypted call{'' if n == 1 else 's'} missed so far." if n else "")})
    elif empty:
        n = missed(since.get("empty", time.time()))
        out.append({"what": "empty", "title": f"{empty} encryption key{' has' if empty == 1 else 's have'} to be entered again", "button": "Enter keys", "page": "keys",
                    "text": "Keys that are kept in memory only are gone after a restart. Calls that use them are not heard or recorded." + (f" {n} call{'' if n == 1 else 's'} missed so far." if n else "")})
    if vault.state["error"]:
        out.append({"what": "sealing", "title": "Some recordings of encrypted calls are not locked yet", "button": "Look", "page": "keys", "text": vault.state["error"]})
    return out


def shown():
    """For administrators, with what the computer itself complains about. That has its own messages, see health.py."""
    return [{**x, "since": int(since.get(x["what"], time.time()))} for x in find()] + [{**x, "button": "Look", "page": "system"} for x in health.low]


OVER = {"locked": ("The encryption keys are unlocked", "Encrypted calls are heard and recorded again."),
        "empty": ("The encryption keys are back", "Encrypted calls are heard and recorded again."), "sealing": ("The recordings are locked now", "Nothing is left to do.")}


def tick(now=None):
    now = now or time.time()
    with lock:
        found = {x["what"]: x for x in find()}
        for k in [k for k in since if k not in found]:
            del since[k]
            if told.pop(k, None) and not (k == "locked" and "empty" in found):
                alerts.send("action", *OVER[k], None, "ConvWatch no longer needs you")
        fresh = [k for k in found if k not in since]
        for k in fresh:
            since[k] = now
        every = settings["remind_hours"] * 3600
        for k, x in found.items():
            if k not in told or every and now - told[k] >= every:
                again = k in told
                told[k] = now
                alerts.send("action", ("Still waiting: " if again else "Action needed: ") + x["title"], x["text"] + f" Open ConvWatch, Settings, {'Encryption keys' if x['page'] == 'keys' else 'System'}.", None, "ConvWatch needs you", problem=k)
    if fresh:
        live.send({"t": "settings"})


def loop():
    while True:
        try:
            tick()
        except Exception as e:
            log("attention:", repr(e))
        time.sleep(10)
