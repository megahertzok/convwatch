"""How encryption keys are kept: nothing readable on the disk once they are locked or only in memory."""
import base64, json, os, sys, tempfile, unittest

os.environ["CONVWATCH_DATA"] = tempfile.mkdtemp()
os.environ["CONVWATCH_SHM"] = tempfile.mkdtemp()
for name in [os.path.splitext(f)[0] for f in os.listdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) if f.endswith(".py")]:
    sys.modules.pop(name, None)  # another test file may have loaded these with its own empty folder
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server
core, backup, keyring = server.core, server.backup, server.core.keyring
AES, DES, PHRASE = "00112233445566778899aabbccddeeff0123456789abcdeffedcba9876543210", "133457799bbcdff1", "correct horse battery"


class Page:
    user, role = {"id": "x"}, {"admin": True}
    phrase_opens = server.Handler.phrase_opens

    def reply(self, r):
        self.sent = r


def ask(name, **b):
    getattr(server.Handler, name)(p := Page(), b)
    return p.sent


def on_disk():
    """Every form a key could have in any file of the data folder."""
    everything = b"".join(open(os.path.join(d, f), "rb").read() for d, _, fs in os.walk(core.DATA) for f in fs).lower()
    return [k for k in (AES, DES) if any(x in everything for x in (k.encode(), k[:16].encode(), bytes.fromhex(k)[:8], base64.b64encode(bytes.fromhex(k))[:10].lower()))]


def boot(reboot):
    """A new process with the same disk. A reboot also empties the memory."""
    if reboot and os.path.isdir(core.ring.shm):
        for f in os.listdir(core.ring.shm):
            os.remove(os.path.join(core.ring.shm, f))
    core.keys.clear()
    core.keys.update(core.ring.load())
    core.save_keys()
    return {k: v["key"] for k, v in core.keys.items()}


class Keep(unittest.TestCase):
    def setUp(self):
        server.radio.keys_changed = lambda: None
        server.people.wrong.clear()
        for f in ("keyring.json", "keys.json"):
            if os.path.exists(core.P(f)):
                os.remove(core.P(f))
        boot(True)
        ask("key_add", kid="0A01", label="TAC", type="aes256", key=AES), ask("key_add", kid="0F02", label="Old", type="des", key=DES)
        self.both = {"0A01": AES, "0F02": DES}

    def csv(self):
        return open(core.ring.csv).read()

    def test_as_a_file(self):
        self.assertEqual((sorted(on_disk()), boot(True)), (sorted([AES, DES]), self.both))
        self.assertIn(AES[:16], self.csv())
        self.assertFalse(os.path.exists(core.P("keys.csv")))

    def test_locked(self):
        os.makedirs(core.P("before-restore"), exist_ok=True)
        for f in ("keys.csv", "before-restore/keys.json"):
            open(core.P(f), "w").write(AES)
        with self.assertRaises(core.Bad):
            ask("keys_mode", mode="locked", passphrase="short")
        ask("keys_mode", mode="locked", passphrase=PHRASE)
        self.assertEqual(on_disk(), [])
        self.assertNotIn(PHRASE.encode(), open(core.P("keyring.json"), "rb").read())
        self.assertEqual(boot(False), self.both, "an update does not lock")
        ask("key_add", kid="0F03", label="New", type="des", key=DES)
        self.assertEqual(on_disk(), [])
        self.assertEqual(set(boot(True).values()), {""})
        self.assertNotIn(DES, self.csv())
        self.assertFalse(core.have_key(0x84, 0x0A01))
        self.assertEqual([(k["kid"], k["label"], k["have"]) for k in core.key_list()][0], ("0A01", "TAC", False))
        for name, b in (("key_add", {"kid": "1", "type": "des", "key": DES}), ("key_remove", {"kid": "0A01"}), ("keys_import", {"csv": "x"}), ("keys_mode", {"mode": "open"}), ("keys_lock", {}), ("keys_unlock", {"passphrase": "wrong"})):
            with self.assertRaises(core.Bad):
                ask(name, **b)
        self.assertTrue(ask("keys_unlock", passphrase=PHRASE)["locked"] is False)
        self.assertTrue(core.have_key(0x84, 0x0A01) and core.have_key(0x81, 0x0F03))
        self.assertIn(AES[:16], self.csv())
        with self.assertRaises(core.Bad):
            ask("keys_mode", mode="open", current="wrong")
        ask("keys_mode", mode="locked", current=PHRASE, passphrase="another good phrase")
        ask("keys_lock")
        self.assertNotIn(AES[:16], self.csv())
        self.assertNotIn(AES, "".join(open(os.path.join(core.ring.shm, f)).read() for f in os.listdir(core.ring.shm)))
        with self.assertRaises(core.Bad):
            ask("keys_unlock", passphrase=PHRASE)
        ask("keys_unlock", passphrase="another good phrase")
        ask("keys_mode", mode="open", current="another good phrase")
        self.assertEqual({k: boot(True)[k] for k in self.both}, self.both)

    def test_memory_only(self):
        ask("keys_mode", mode="memory")
        self.assertEqual((on_disk(), boot(False)), ([], self.both))
        self.assertEqual((set(boot(True).values()), core.keys_state()["empty"]), ({""}, 2))
        ask("key_add", kid="0A01", label="TAC 1", type="aes256", key="", replace="0A01")
        ask("key_add", kid="0A01", label="TAC 1", type="aes256", key=AES, replace="0A01")
        rows = ask("keys_import", csv=f"name,key_id_hex,key_id_decimal,type,key\nOld,0F02,,DES,{DES}\n", save=True)["rows"]
        self.assertEqual((rows[0]["result"], on_disk(), boot(False)), ("new", [], self.both))
        ask("keys_lock")
        self.assertEqual(set(boot(False).values()), {""})

    def test_guessing_is_limited(self):
        ask("keys_mode", mode="locked", passphrase=PHRASE)
        ask("keys_lock")
        work, keyring.WORK["n"] = keyring.WORK["n"], 2
        for _ in range(10):
            with self.assertRaisesRegex(core.Bad, "not the passphrase"):
                ask("keys_unlock", passphrase="guess")
        with self.assertRaisesRegex(core.Bad, "Too many"):
            ask("keys_unlock", passphrase=PHRASE)
        keyring.WORK["n"] = work
        ask("keys_reset")
        self.assertEqual((core.keys, core.ring.mode), ({}, "open"))

    def test_backups(self):
        copy = lambda: json.loads(json.dumps(backup.read(base64.b64encode(backup.make("backup phrase 12", "t")).decode(), "backup phrase 12")))
        plain = copy()
        ask("keys_mode", mode="memory")
        self.assertNotIn(AES, json.dumps(copy()))
        ask("keys_mode", mode="locked", passphrase=PHRASE)
        locked = copy()
        self.assertNotIn(AES, json.dumps(locked))
        self.assertIn("2 keys, locked", backup.about(locked)["parts"]["keys"])
        ask("key_remove", kid="0A01")
        boot(True)
        backup.apply(plain, ["keys"])  # keys from an old backup come in unlocked, and are locked away with the next unlock
        boot(True)
        self.assertEqual(core.keys_state()["loose"], 2)
        ask("keys_unlock", passphrase=PHRASE)
        self.assertEqual((on_disk(), boot(False)), ([], self.both))
        ask("keys_mode", mode="open", current=PHRASE)
        backup.apply(locked, ["keys"])
        self.assertEqual(set(boot(True).values()), {""})
        ask("keys_unlock", passphrase=PHRASE)
        self.assertEqual(boot(False), self.both)

    def test_a_failed_change_keeps_the_keys(self):
        real = core.ring.open_box
        core.ring.open_box = lambda *a: (_ for _ in ()).throw(OSError("disk"))
        try:
            with self.assertRaises(OSError):
                ask("keys_mode", mode="locked", passphrase=PHRASE)
        finally:
            core.ring.open_box = real
        self.assertEqual(boot(True), self.both)

    def test_someone_elses_folder(self):
        r = keyring.Ring(core.DATA, core.write_private, core.read_json, tempfile.mkdtemp())
        os.symlink(tempfile.mkdtemp(), r.shm)
        with self.assertRaises(OSError):
            r.memory()
        r.save({"0A01": {"label": "", "type": "aes256", "key": AES}})  # kept as a file, so the decoder can still have it
        with open(r.csv) as f:
            self.assertEqual((r.csv, AES[:16] in f.read()), (core.P("keys.csv"), True))
        with self.assertRaises(OSError):
            r.change("memory", "", {"0A01": {"label": "", "type": "aes256", "key": AES}})
        os.remove(core.P("keys.csv"))

    def test_history_never_says_a_key(self):
        a = server.audit.snap(server.people)
        ask("keys_mode", mode="locked", passphrase=PHRASE), ask("keys_lock")
        self.assertEqual(server.audit.compare(a, server.audit.snap(server.people)), [])


if __name__ == "__main__":
    unittest.main()
