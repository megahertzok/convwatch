"""How encryption keys are kept: nothing readable on the disk once they are locked or only in memory."""
import base64, gzip, json, os, shutil, struct, sys, tempfile, unittest

os.environ["CONVWATCH_DATA"] = tempfile.mkdtemp()
os.environ["CONVWATCH_SHM"] = tempfile.mkdtemp()
for name in [os.path.splitext(f)[0] for f in os.listdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) if f.endswith(".py")]:
    sys.modules.pop(name, None)  # another test file may have loaded these with its own empty folder
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server
core, backup, keyring = server.core, server.backup, server.core.keyring
AES, DES, PHRASE = "00112233445566778899aabbccddeeff0123456789abcdeffedcba9876543210", "133457799bbcdff1", "correct horse battery"

# Made with DVMProject/pyekc, with invented keys: the older layout of KFDtool and the newer one of kfdekc.
KFDTOOL = (
    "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"
    "KKb/yziv76DykZUKJ8CwAA"
)
KFDEKC = (
    "lA0AAB+LCAAeUjVrAv+NV8myrEiO/ZVnr5ZYJfPUdt8tY54JZgh2zDNBMMPXd2S2VWVlWy2KlSTckesgHZe+/nEO/Y+9mJfmNf76Cf8G/fxRjNkrb8bq10/fE/9O/fzH99djW4uZe41r0ozF/Nf131"
    "9acfHF3OzJ+jF+f/0pM331mpu1Hr4tVuNF5Av8T+++5GSp/1RdmcHhz9K/Wr/cpF+/t5xlMaZ6N7bSZFCNrtFzEbIM2fSLvdL1EG53gvNWGwf/1xf4x5Yv5XP0Pzxyr21cv2Ho9+cL/H/m34PQi7Fa"
    "62/04/xP7Q/538MTxmy+prXI+WRNfnjXVPz6Wa/r9D8geBzHbwf622uuQASCYBDCwA+8Hzz/JvTFUIzrzx8ffVz+iw0//+Xo49Qo1vqV//gXGv/F/qRYEJz4e5ZmP3+A319cM9XF/PuJ/ykHSb8V31"
    "eASziKU4cM63JbZIRHVPpMUAYdQonszjJ83rCwhQ82Enh5C0pXu8vL3jTRMo/yxa/2KqPT8pJLvTnLON1Qqw1PZ8A7p00mNzQHV14Jk8TsGMJEAKmiB9yUpTY2vvrY+7oLUF2FW+r5bK8rx3YXqBAt"
    "gz9BMJgj7KERegNsjDzs96yHDQaSvY+JUnSXSUCuumMisaznG6moTk+DKdrn1nHDeMA1RHgTspsnuKpXYZwuD6V6YGn7rhWZ9wsX801pzrPNEeRDGbiqThppnHtklmeZWQqHViEjsud2s/TyBPwwR0"
    "AhtAFTqWCjKd0d0DJrQZZo78k+CjAz01Hpqqb3Y0hx+mmRggPItskjEr4PNrpNR5WMcADxiI3T+8Py2YF3fCzxCbaiceJp+0sbiYl3nuCVai0/sPvdNprOZ4o8YNU2sXboNgKTr2BbwfSJWwllUpVd"
    "queOwTsZOVDELbe1MC4R1Y9xBik8MxE64yY8eGQQfHeQnry2Vq9liLPkvrcfJ7BRVBi+0/3FbBvdrxEpSc4s4AZE5GtaTRRnpG6OTuQSFyLy9M1GC9gL1u64GLDpvaGbe1nrKSEx1/dBwEOpNKwc//"
    "7kVUL7N0G20EQvqlzaCqjVrMiatZyVmvG+NaeExeQkda1DtvNO8kZsYMnDgFVdMtiP20ks9hfUaksfM+DWHLGSFBFRruXKjixfjd185Wl6Oj6LQyfO9JCNHPU74/qqvBE6up+qj/qSzj48MYUIBeLD"
    "3UOfhnD5iGweGTKG4xggsRxVj1qsJhaI/QLu486SQCGde14ennePruQUs09hHZmnIRlIXJiSLI78Qa1wRwTlU6WyfiNj25VyXB72Rl61qsmAuDVm19LdLj5DswzMBC9wNKiqxj9Uc+pAW64J+L0rg4"
    "69zwnMs/MDgjSLwTAeCu2pLvfYNqPLEPNiYQcEGNZ8D62m5X1XU91wCVALWWk3g2q5pL7XTVLInXyG6laOyQRFk+olX2feLadce86TvKQ589OXD4FqoRX6Mvo3RJAWFlRbhHMo0ozO0JAjwTIpN7o3"
    "6W46ZDCBVXE+8EZAFBleh8RTDZZO00JLlpI/FmfrvQjPcm6YYEnNNMn4fNolYovI+A9wwua6cXgAJm4ju2F0tlsDMu0PKcE9G6oMItC3gXh2OCZ6NwXcaHzjdaLl6eLrRZHgW0ORc0HO6WlRk7DEMh"
    "NRXDTjcsSeGB2LmWY+fVtl13lQRIZUxRZckgg8JVCOiGdwNyok7jSj6FriUlLDZd7NweZMn32ilnvMai0wkQAjfkDbDFGkjwMmwZuoC69569M8tf5h0hd4DZ9aPqvoyM1OAEWCGDEvXJ6kOx55yxQx"
    "Z1ntePkRIosXrqYfKuV4thgpyItzl5Gz6hYVUTlQh04kFV7kYD/Kq7Mpl72Oyqgs4cOXp0+xk7t/7rU4wpFNrcX5AQ0pf/vsyVzyo4sUxfVn06V9grYXbwIgrdQ+lSIT4Rt6XolGb95NmW4rCNF8r3"
    "TrmA8GEI7wTWLzYciidOpLfOcDR1dawZBd4TyU8OoJiVu6FRo0LH6uTyf1m3iKBzHBHwkqFefiEne6Ip5Z0VHOxleEFjV6btMzgW/bbc6U8tJimo33cdVDF2NZ2AoPOqIX6wLIA+ma44UxkIGwSWsD"
    "rzra4EC0dXiSzLUVjNGfwRbAK0f40Jp5hcbn/1TscWBZEl0bSDOk6VT8Huhmf5lGgdvzQZ0JVjJdZlQ3VG7RK9sfR34gj7DM5dlxtL0gE3HR9quD2Qf69CTYyDZUtuX7gUHzkFrwy+CiKhps3qP5c5"
    "elyMfXKXO4hAMbA2euEGuYWJghgQvInulGqLnnYtgD+mjAy8UhVL5TNuUXl9y6o44VAeDeKmsT0ip7DW+vUh4CeK9ZaQAf9BZYcXA1XOSQLP98C0bkMoyVL+2clUVQYHEPwwjwCG14M/UJPtejqF/a"
    "Mwl6UHoDluOopiEe1JMBd29Z3xPHnjgWJ1x1zh/qcfSB1CJ8GO+Hh4fNNVfEsA5HAwSWCD4EVf8Uf+dd3dgMEGQmlJ5gjFL3nSGy28rQkbk5yocK4UNplJeJnuDMZuZbqfwpbXrokdFbvOs8J4ezQw"
    "3wczmm7uzhWhI0sHkFj+cOPmr9fhv1qF7E56ZUfGZd7TgZ7ir51F27Qt2N1AQ9CSymwoVZqU7or2CJ3j7oj5iyP/YBVVKqmOq2jtxjvcm11JL8pQElLx4wkjlSztCq6K7Q4vgOwtF4rlJlOPit1nKz"
    "eJUUPky44IdxHHLikREBQuz4EaMHMMSxyRJMz5H5WSRjoRlm0FLtgll6ztkZQ6lOo9cRO5W96uB868xPPCZX6JN/DZ1iIP0ILvM6UzGWm+GZxLwDCMMgGAYDtgHmoSoSec0NW9jj9hhquHBuOzTVA1"
    "eoxATRPOyh3KFq8FBAenNYZlgn3GNCXk2i78UKC3sPxhd4+KnT66IVGqYfGRYkl7gQuqse8P2QSaplKGU6bbYTQ5wV7JvRoE/fKI7IvGpkcpemchu6oNzOXo0Ygr0CTCMX1JKdNOgg1wEP8VaS9HDv"
    "3CLIUPfyUPOxUCkiZehjLXP8jt6Ea7MadKgj/QMkWwXZAiHnE+95mNJf+1WDA+cRFPbmkkFPjaDXF2oAnmYC4SWcC1aocQw8Ek5x+28t/PQgrcgfEtBhzyNRB+4AJLTNjSi4KFjcgCZqjEMnp1T19n"
    "mlfP9iHYiT31oZ4BkB9HMQeQghNOWqBRqBo75KWQPr4ltd3qSARIYiv3QmyPnXWSMW9YQakIZxPYTrKkoKD2LrinIKpZNZE7IjT4ltKzVsIYHWYAwn4B2dB6CYUNBWRA64AhO5/vE2rDCJq6ogCG7D"
    "YnV+9tWj6EMm1BXEjax+TmbbtR1W+rDymvMX87aM2i5SFo56NO7zRZOyIsMyEZSKukL55JV8MpBlfn2Gj3/vsv+p/V//Df5lgvjof52uvv8XjUuX/JQNAAA="
)


class Page:
    user, role = {"id": "x"}, {"admin": True}
    phrase_opens, keys_moved = server.Handler.phrase_opens, server.Handler.keys_moved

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
        shutil.rmtree(core.ring.shm)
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
        with self.assertRaises(core.Bad):
            ask("keys_mode", mode="memory")
        ask("keys_mode", mode="memory", passphrase=PHRASE)
        self.assertEqual((on_disk(), boot(False)), ([], self.both))
        self.assertEqual((set(boot(True).values()), core.keys_state()["empty"]), ({""}, 2))
        with self.assertRaises(core.Bad):
            ask("key_add", kid="0A01", label="TAC 1", type="aes256", key=AES, replace="0A01")
        ask("keys_unlock", passphrase=PHRASE)
        self.assertEqual(core.keys_state()["empty"], 2, "the passphrase opens the recordings, the keys are gone")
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
        ask("keys_mode", mode="memory", passphrase=PHRASE)
        self.assertNotIn(AES, json.dumps(copy()))
        ask("keys_mode", mode="locked", current=PHRASE, passphrase=PHRASE)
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
            r.change("memory", PHRASE, {"0A01": {"label": "", "type": "aes256", "key": AES}})
        os.remove(core.P("keys.csv"))

    def test_history_never_says_a_key(self):
        a = server.audit.snap(server.people)
        ask("keys_mode", mode="locked", passphrase=PHRASE), ask("keys_lock")
        self.assertEqual(server.audit.compare(a, server.audit.snap(server.people)), [])



class Containers(unittest.TestCase):
    def setUp(self):
        server.radio.keys_changed = lambda: None
        core.keys.clear()

    def test_both_layouts(self):
        for file, more in ((KFDTOOL, 0), (KFDEKC, 1)):
            core.keys.clear()
            rows = ask("keys_import", ekc=file, password="p\u00e4ss word")["rows"]
            self.assertEqual(([r["result"] for r in rows], core.keys), (["new"] * 3 + ["error"] * (2 + more), {}))
            self.assertIn("protects other keys", rows[3]["why"])
            self.assertIn("85", rows[4]["why"])
            self.assertNotIn(AES, json.dumps(rows))
            ask("keys_import", ekc=file, password="p\u00e4ss word", save=True)
            self.assertEqual({k: (v["label"], v["type"], v["key"]) for k, v in core.keys.items()},
                             {"0A01": ("TAC 1 & 2", "aes256", AES), "0F02": ("Mutual aid", "des", DES), "0064": ("Old", "adp", "0123456789")})
            self.assertEqual([r["result"] for r in ask("keys_import", ekc=file, password="p\u00e4ss word")["rows"]][:3], ["same"] * 3)

    def test_what_is_refused(self):
        b64 = lambda x: base64.b64encode(struct.pack("<I", len(x)) + gzip.compress(x)).decode()
        whole = gzip.decompress(base64.b64decode(KFDTOOL)[4:])
        for file, password, why in ((KFDTOOL, "wrong", "Wrong password"), ("bm90IGE=", "x", "not a key container"), ("%%%", "x", "one piece"), (KFDTOOL[:-40], "x", "not a key container"),
                                    (b64(b"<a/>"), "x", "not a key container"), (b64(b"<!DOCTYPE a [<!ENTITY b 'c'>]><a>&b;</a>"), "x", "not a key container"), (b64(b"\0" * 9_000_000), "x", "not a key container"),
                                    (b64(whole.replace(b"SHA512", b"SHA999")), "x", "newer or unknown"), (b64(whole.replace(b">100000<", b">999999999<")), "x", "damaged")):
            with self.assertRaisesRegex(core.Bad, why):
                ask("keys_import", ekc=file, password=password)
        self.assertEqual(core.keys, {})


if __name__ == "__main__":
    unittest.main()
