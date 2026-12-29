"""Who may sign in, what they may do, and the one-time codes for signing in away from home.

Every check happens here or in SQL built here, never in the browser.
"""
import base64, hashlib, hmac, json, os, re, secrets, threading, time

from core import Bad, P, read_json, write_private

PERMS = {
    "live": "Listen live", "recordings": "Play and download recordings", "clear": "Hear and see unencrypted calls",
    "locations": "See locations and the map", "names": "Edit names", "alarms": "Clear emergency alarms",
    "keep": "Keep recordings forever", "incidents": "See and edit incidents", "recaps": "Ask Claude for recaps", "export": "Export call logs", "expert": "See the raw signaling log",
}
BUILTIN = [
    {"id": "admin", "name": "Administrator", "perms": list(PERMS), "channels": None, "tgs": None, "keys": None, "admin": True, "fixed": True},
    {"id": "editor", "name": "Editor", "perms": list(PERMS), "channels": None, "tgs": None, "keys": None, "builtin": True},
    {"id": "listener", "name": "Listener", "perms": ["live", "recordings", "clear"], "channels": None, "tgs": None, "keys": None,
     "builtin": True},
]
CODE_MINUTES = (15, 60, 1440)
CODE_SESSION = 7 * 86400  # someone who signs in with a code should save a passkey to stay longer
MAX_CODES, MAX_WRONG = 10, 50


def hash_password(pw, salt=None):
    salt = salt or secrets.token_bytes(16)
    d = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1)
    return base64.b64encode(salt).decode() + "$" + base64.b64encode(d).decode()


def password_ok(pw, stored):
    return hmac.compare_digest(hash_password(pw, base64.b64decode(stored.split("$")[0])), stored)


NOBODY = hash_password(secrets.token_hex(8))  # an unknown name takes as long to refuse as a wrong password


def clean_name(name):
    name = str(name).strip()
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._@-]{1,39}", name):
        raise Bad("Usernames are 2 to 40 letters, digits, dots, dashes, underscores or @.")
    return name


def clean_password(pw):
    if len(str(pw)) < 8:
        raise Bad("Use at least 8 characters for a password.")
    return str(pw)


class Users:
    """users.json, re-read whenever the command line tool changes it."""

    def __init__(self):
        self.path, self.mu, self.stamp = P("users.json"), threading.RLock(), None
        self.users, self.roles, self.wrong = [], [], {}
        self.migrate()

    def migrate(self):
        """Before there were users there was one password. Its owner becomes the administrator, 'admin'."""
        if os.path.exists(self.path) or not os.path.exists(P("password")):
            return
        owner = secrets.token_hex(8)
        self.users = [{"id": owner, "name": "admin", "role": "admin", "hash": open(P("password")).read().strip(),
                       "stamp": str(os.stat(P("password")).st_mtime_ns), "off": False, "added": int(time.time())}]
        self.save()
        passkeys = read_json(P("passkeys.json"), [])
        if passkeys:
            write_private(P("passkeys.json"), json.dumps([{"user": owner, **p} for p in passkeys]))

    def owner(self):
        self.load()
        return next((u["id"] for u in self.users if u["role"] == "admin"), None)

    def load(self):
        with self.mu:
            try:
                stamp = os.stat(self.path).st_mtime_ns
            except FileNotFoundError:
                return
            if stamp != self.stamp:
                d = read_json(self.path, {})
                self.users, self.roles, self.stamp = d.get("users", []), d.get("roles", []), stamp

    def save(self):
        with self.mu:
            write_private(self.path, json.dumps({"users": self.users, "roles": self.roles}, indent=1))
            self.stamp = os.stat(self.path).st_mtime_ns

    def any(self):
        self.load()
        return bool(self.users)

    def get(self, uid):
        self.load()
        return next((u for u in self.users if u["id"] == uid), None)

    def named(self, name):
        self.load()
        return next((u for u in self.users if u["name"].lower() == str(name).strip().lower()), None)

    # ---- roles
    def all_roles(self):
        self.load()
        mine = {r["id"]: r for r in self.roles}
        return [mine.pop(b["id"], b) if not b.get("fixed") else b for b in BUILTIN] + list(mine.values())

    def role(self, user):
        rs = {r["id"]: r for r in self.all_roles()}
        # A role that vanished leaves its people with nothing, never with more.
        return rs.get(user["role"]) or {"id": "", "name": "No role", "perms": [], "channels": [], "tgs": [], "keys": []}

    def save_role(self, b):
        scope = lambda v, clean: None if v is None else sorted({clean(x) for x in v if clean(x) is not None}) if isinstance(v, list) else []
        num = lambda x: int(x) if str(x).isdigit() and int(x) <= 0xFFFFFF else None
        kid = lambda x: str(x).upper() if re.fullmatch(r"[0-9A-Fa-f]{4}|[Bb][Pp]", str(x)) else None
        name = str(b.get("name", "")).strip()[:40]
        if not name:
            raise Bad("Give the role a name.")
        rid = str(b.get("id") or "")
        with self.mu:
            known = {r["id"]: r for r in self.all_roles()}
            if rid and rid not in known:
                raise Bad("That role was removed.")
            if known.get(rid, {}).get("fixed"):
                raise Bad("The Administrator role cannot be changed, so nobody can lock everyone out.")
            if any(r["name"].lower() == name.lower() and r["id"] != rid for r in known.values()):
                raise Bad("Another role already has that name.")
            r = {"id": rid or secrets.token_hex(6), "name": name, "perms": [p for p in PERMS if p in (b.get("perms") or [])],
                 "channels": scope(b.get("channels"), num), "tgs": scope(b.get("tgs"), num), "keys": scope(b.get("keys"), kid)}
            if known.get(rid, {}).get("builtin"):
                r["builtin"] = True
            if "expert" in r["perms"] and (r["tgs"] is not None or r["keys"] is not None or "clear" not in r["perms"]):
                raise Bad("The raw signaling log shows every talkgroup and key ID, so it needs all talkgroups, all keys and "
                          "unencrypted calls allowed.")
            self.roles = [x for x in self.roles if x["id"] != r["id"]] + [r]
            self.save()
        return r

    def remove_role(self, rid):
        with self.mu:
            r = next((r for r in self.all_roles() if r["id"] == rid), None)
            if not r or r.get("builtin") or r.get("fixed"):
                raise Bad("That role cannot be removed.")
            if any(u["role"] == rid for u in self.users):
                raise Bad("Someone still has that role. Give them another one first.")
            self.roles = [x for x in self.roles if x["id"] != rid]
            self.save()

    # ---- users
    def save_user(self, b):
        with self.mu:
            self.load()
            uid, name = str(b.get("id") or ""), clean_name(b.get("name", ""))
            u = self.get(uid) if uid else {"id": secrets.token_hex(8), "added": int(time.time()), "hash": "", "stamp": secrets.token_hex(8)}
            if not u:
                raise Bad("That user was removed.")
            other = self.named(name)
            if other and other["id"] != u["id"]:
                raise Bad("That username is taken.")
            role = str(b.get("role", ""))
            if role not in {r["id"] for r in self.all_roles()}:
                raise Bad("Choose a role.")
            new = {**u, "name": name, "role": role, "off": bool(b.get("off"))}
            if b.get("password"):
                new["hash"], new["stamp"] = hash_password(clean_password(b["password"])), secrets.token_hex(8)
            left = [x for x in self.users if x["id"] != u["id"]] + [new]
            self.keep_an_admin(left)
            self.users = sorted(left, key=lambda x: x["name"].lower())
            self.save()
        return new

    @staticmethod
    def keep_an_admin(users):
        if not any(u["role"] == "admin" and not u["off"] and u["hash"] for u in users):
            raise Bad("At least one administrator with a password has to stay, or nobody could manage ConvWatch.")

    def remove_user(self, uid):
        with self.mu:
            left = [x for x in self.users if x["id"] != uid]
            self.keep_an_admin(left)
            self.users = left
            self.save()

    def set_style(self, uid, style):
        """Which interface this person sees. Classic until they pick the new one themselves."""
        if style not in ("classic", "new"):
            raise Bad("Unknown look.")
        with self.mu:
            self.load()
            self.get(uid)["style"] = style
            self.save()

    def set_password(self, uid, pw):
        with self.mu:
            u = self.get(uid)
            u["hash"], u["stamp"] = hash_password(clean_password(pw)), secrets.token_hex(8)
            self.save()
            return u

    def admin_password(self, name, pw):
        """From the command line, which already needs root: make the user if new, and always leave them able to sign in as admin."""
        with self.mu:
            self.load()
            u = self.named(name) if name else self.get(self.owner())
            if u:
                u["off"] = False
                if name and not self.owner():
                    u["role"] = "admin"
                return self.set_password(u["id"], pw)
            if name and self.users:
                raise Bad(f"There is no user named {name}. Add people in the web page.")
            return self.save_user({"name": name or "admin", "role": "admin", "password": pw})

    def seen(self, uid, how):
        with self.mu:
            u = self.get(uid)
            u["seen"], u["how"] = int(time.time()), how
            self.save()

    # ---- wrong guesses
    def guard(self, who, limit=10, minutes=5):
        now = time.time()
        with self.mu:
            for k in [k for k, v in self.wrong.items() if v[-1] < now - 3600]:
                del self.wrong[k]
            recent = [t for t in self.wrong.get(who, []) if t > now - minutes * 60]
            if len(recent) >= limit:
                raise Bad(f"Too many wrong tries. Wait {minutes} minutes.")

    def miss(self, who):
        with self.mu:
            self.wrong.setdefault(who, []).append(time.time())

    def sign_in(self, name, pw, ip):
        self.guard("ip " + ip)
        self.guard("everyone", 60)
        u = self.named(name)
        good = password_ok(str(pw), (u or {}).get("hash") or NOBODY)
        if not u or not good or u["off"]:
            self.miss("ip " + ip)
            self.miss("everyone")
            raise Bad("Wrong username or password.")
        self.seen(u["id"], "password")
        return u


class Codes:
    """Six digits, good once, for one person. Guessing is hopeless because wrong tries run out long before the numbers do."""

    def __init__(self, users):
        self.users, self.path, self.mu = users, P("codes.json"), threading.RLock()

    def load(self):
        d = read_json(self.path, {"codes": [], "wrong": 0})
        d["codes"] = [c for c in d["codes"] if c["exp"] > time.time()]
        if not d["codes"]:
            d["wrong"] = 0
        return d

    def active(self):
        with self.mu:
            return [{"user": c["user"], "exp": int(c["exp"])} for c in self.load()["codes"]]

    def make(self, uid, minutes):
        u = self.users.get(uid)
        if not u or u["off"]:
            raise Bad("Choose a user who is allowed to sign in.")
        if self.users.role(u).get("admin"):
            raise Bad("Administrators cannot use codes. A guessed code must never give away the controls. Use a passkey.")
        if minutes not in CODE_MINUTES:
            raise Bad("Choose how long the code lasts.")
        with self.mu:
            d = self.load()
            d["codes"] = [c for c in d["codes"] if c["user"] != uid]
            if len(d["codes"]) >= MAX_CODES:
                raise Bad("Ten codes are already waiting to be used. Cancel one first.")
            salt = bytes.fromhex(d.setdefault("salt", secrets.token_hex(16)))
            while True:
                code = f"{secrets.randbelow(10 ** 6):06d}"
                h = self.digest(code, salt)
                if all(c["hash"] != h for c in d["codes"]):
                    break
            d["codes"].append({"hash": h, "user": uid, "exp": time.time() + minutes * 60})
            write_private(self.path, json.dumps(d))
        return code

    @staticmethod
    def digest(code, salt):
        return hashlib.scrypt(code.encode(), salt=salt, n=2 ** 12, r=8, p=1).hex()

    def cancel(self, uid):
        with self.mu:
            d = self.load()
            d["codes"] = [c for c in d["codes"] if c["user"] != uid]
            write_private(self.path, json.dumps(d))

    def use(self, code, ip):
        self.users.guard("code " + ip, 5, 15)
        code = re.sub(r"[\s-]", "", str(code))
        with self.mu:
            d = self.load()
            h = self.digest(code, bytes.fromhex(d.get("salt", "00"))) if re.fullmatch(r"[0-9]{6}", code) else ""
            hit = next((c for c in d["codes"] if hmac.compare_digest(c["hash"], h)), None)
            if hit:
                d["codes"].remove(hit)
                write_private(self.path, json.dumps(d))
                u = self.users.get(hit["user"])
                if u and not u["off"] and not self.users.role(u).get("admin"):
                    self.users.seen(u["id"], "code")
                    return u
            self.users.miss("code " + ip)
            if d["codes"]:
                d["wrong"] = d.get("wrong", 0) + 1
                if d["wrong"] >= MAX_WRONG:
                    d["codes"] = []  # somebody is guessing: every waiting code is thrown away
                write_private(self.path, json.dumps(d))
        raise Bad("That code is wrong, used or expired.")


# ---------------------------------------------------------------- what a role may see
def may(role, perm):
    return bool(role.get("admin")) or perm in role["perms"]


def limited(role):
    return not role.get("admin") and (role["tgs"] is not None or role["keys"] is not None or "clear" not in role["perms"])


def marks(values):
    return ",".join("?" * len(values)) or "NULL"


def visible(role):
    """SQL for the calls this role may know about."""
    if role.get("admin"):
        return "1=1", []
    where, args = ["1=1"], []
    if role["channels"] is not None:
        where.append(f"chan IN ({marks(role['channels'])})")
        args += role["channels"]
    if role["tgs"] is not None:  # analog has no talkgroups, so channels decide there; calls to one radio are private
        where.append(f"(proto='Analog' OR (NOT to_radio AND tgt IN ({marks(role['tgs'])})))")
        args += role["tgs"]
    if role["keys"] is not None:
        ids = [int(k, 16) for k in role["keys"] if k != "BP"]
        where.append(f"(NOT enc OR (alg AND kid IN ({marks(ids)}))" + (" OR NOT COALESCE(alg,0))" if "BP" in role["keys"] else ")"))
        args += ids
    if "clear" not in role["perms"]:
        where.append("(enc OR kind='signal')")
    return " AND ".join(where), args


def call_ok(role, chan, c):
    """The same rule for a call in progress, as the decoder reports it."""
    if role.get("admin"):
        return True
    if role["channels"] is not None and chan not in role["channels"]:
        return False
    if role["tgs"] is not None and c["kind"] != "analog" and (c["kind"] == "private" or c["tgt"] not in role["tgs"]):
        return False
    if c["enc"]:
        return role["keys"] is None or (f"{c['kid']:04X}" if c["alg"] else "BP") in role["keys"]
    return "clear" in role["perms"]
