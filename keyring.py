"""How encryption keys are kept: as a file, locked with a passphrase, or only in memory.

Whatever the choice, the decoder gets its key list from a folder in memory (/dev/shm), never from the disk. That folder outlives
a restart of ConvWatch, so an update does not lock anything, and is gone after a reboot or a power cut. Someone who is root on the
running computer can read it, as they could read the memory of any program.
"""
import base64, hashlib, json, os, secrets, shutil

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

MAGIC = b"CONVWATCH-KEYS-1"
MODES = ("open", "locked", "memory")
WORK = {"n": 2 ** 15, "r": 8, "p": 1}  # what one guess at the passphrase costs


class Wrong(Exception):
    pass


def stretch(phrase, salt, work):
    return hashlib.scrypt(phrase.encode(), salt=salt, maxmem=2 ** 28, dklen=32, **work)


b64, raw = lambda b: base64.b64encode(b).decode(), base64.b64decode


class Ring:
    def __init__(self, folder, write, read, shm=None):
        self.write, self.read = write, read
        self.plain, self.file = os.path.join(folder, "keys.json"), os.path.join(folder, "keyring.json")
        self.trace = [os.path.join(folder, "keys.csv"), os.path.join(folder, "before-restore", "keys.json")]
        self.shm = os.path.join(shm or os.environ.get("CONVWATCH_SHM", "/dev/shm"), f"convwatch-{os.getuid()}-{hashlib.sha256(os.path.abspath(folder).encode()).hexdigest()[:8]}")
        self.csv = os.path.join(self.shm, "keys.csv")
        self.mode, self.box, self.secret = "open", None, None

    @property
    def locked(self):
        return self.mode == "locked" and self.secret is None

    def memory(self):
        """The folder in memory. Everyone may write in /dev/shm, so one that somebody else made is refused."""
        try:
            os.mkdir(self.shm, 0o700)
        except FileExistsError:
            s = os.lstat(self.shm)
            if s.st_uid != os.getuid() or s.st_mode & 0o170077 != 0o040000:
                raise OSError(f"{self.shm} belongs to someone else")
        return self.shm

    def load(self):
        """What is known at the start. A key without its value has "key": "". Only reads, because the command line uses it too."""
        d, keys = self.read(self.file, None), self.read(self.plain, {})
        self.mode, self.box, self.secret = (d or {}).get("mode", "open"), (d or {}).get("box"), None
        if self.mode == "open":
            return keys
        out = {k: {**v, "key": ""} for k, v in d["names"].items()}
        try:
            self.memory()
            live = self.read(os.path.join(self.shm, "ring.json"), {})
        except (OSError, ValueError):
            live = {}
        if live.get("mode") == self.mode and live.get("salt") == (self.box or {}).get("salt"):
            for k, v in live["keys"].items():
                if k in out:
                    out[k]["key"] = v
            self.secret = raw(live["secret"]) if live.get("secret") else None
        # Keys that came in unlocked: from a restored backup, or entered in an older version after going back to it.
        return {**out, **keys}

    def save(self, keys):
        if self.mode == "open":
            self.write(self.plain, json.dumps(keys))
            if os.path.exists(self.file):
                os.remove(self.file)
        elif not self.locked:
            names = {k: {x: y for x, y in v.items() if x != "key"} for k, v in keys.items()}
            if self.mode == "locked":
                nonce = secrets.token_bytes(12)
                data = json.dumps({k: v["key"] for k, v in keys.items()}).encode()
                self.box.update(nonce=b64(nonce), data=b64(AESGCM(self.secret).encrypt(nonce, data, MAGIC)))
            self.write(self.file, json.dumps({"mode": self.mode, "names": names, "box": self.box}))
            if self.mode == "locked":
                self.open_box(self.secret, self.read(self.file, {})["box"])  # what reached the disk opens again, only then the rest goes
            if self.read(self.plain, {}):
                self.write(self.plain, "{}")  # not removed: an older version expects it
        try:
            self.to_memory(keys)
        except OSError:
            if self.mode != "open":
                raise
            self.csv = self.trace[0]  # no usable folder in memory: the keys are a file on this disk anyway
            self.write(self.csv, self.rows(keys))
        for p in self.trace[:1 if self.mode == "open" else 2]:
            if p != self.csv and os.path.exists(p):
                os.remove(p)

    def to_memory(self, keys):
        self.memory()
        ring = os.path.join(self.shm, "ring.json")
        if self.mode == "open" or self.locked:
            if os.path.exists(ring):
                os.remove(ring)
        else:
            self.write(ring, json.dumps({"mode": self.mode, "salt": (self.box or {}).get("salt"), "secret": self.secret and b64(self.secret), "keys": {k: v["key"] for k, v in keys.items()}}))
        self.csv = os.path.join(self.shm, "keys.csv")
        self.write(self.csv, self.rows(keys))

    @staticmethod
    def rows(keys):
        """The decoder's own format."""
        rows = ["keyid(hex),value0,value1,value2,value3"]
        rows += [",".join([k] + [v["key"][i:i + 16] for i in range(0, len(v["key"]), 16)]) for k, v in sorted(keys.items()) if v["key"]]
        return "\n".join(rows) + "\n"

    @staticmethod
    def open_box(secret, box):
        try:
            return json.loads(AESGCM(secret).decrypt(raw(box["nonce"]), raw(box["data"]), MAGIC))
        except InvalidTag:
            raise Wrong()

    def test(self, phrase):
        secret = stretch(phrase, raw(self.box["salt"]), self.box["work"])
        return secret, self.open_box(secret, self.box)

    def unlock(self, phrase, keys):
        """Raises Wrong for a wrong passphrase. Fills in the keys and saves, which also locks away any that came in unlocked."""
        secret, found = self.test(phrase)
        for k, v in found.items():
            if k in keys and not keys[k]["key"]:
                keys[k]["key"] = v
        self.secret = secret
        self.save(keys)

    def forget(self, keys):
        """Empty the memory. With a passphrase that locks the keys, without one they are gone."""
        for v in keys.values():
            v["key"] = ""
        self.secret = None
        self.to_memory(keys)

    def change(self, mode, phrase, keys):
        """Another way to keep them, or a new passphrase."""
        before = self.mode, self.box, self.secret
        self.mode, self.box, self.secret = mode, None, None
        if mode == "locked":
            salt = secrets.token_bytes(16)
            self.box, self.secret = {"salt": b64(salt), "work": WORK}, stretch(phrase, salt, WORK)
        try:
            self.save(keys)
        except BaseException:
            self.mode, self.box, self.secret = before
            if before[0] == "open" and self.read(self.plain, {}) and os.path.exists(self.file):
                os.remove(self.file)  # the old file still has every key
            raise

    def reset(self, keys):
        """The passphrase is lost: throw the locked keys away and start empty."""
        keys.clear()
        self.mode, self.box, self.secret = "open", None, None
        self.save(keys)

    def swap(self):
        """Whether this computer may write memory to its disk. Compressed swap in memory (zram) does not count."""
        try:
            return any(not x.startswith("/dev/zram") for x in open("/proc/swaps").read().splitlines()[1:])
        except OSError:
            return False
