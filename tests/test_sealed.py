"""Once the keys are protected, what was said in encrypted calls is not readable on the disk, and somebody is told when they have to act."""
import base64, io, json, os, shutil, sys, tempfile, time, types, unittest, wave, zipfile

os.environ["CONVWATCH_DATA"] = tempfile.mkdtemp()
os.environ["CONVWATCH_SHM"] = tempfile.mkdtemp()
for name in [os.path.splitext(f)[0] for f in os.listdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) if f.endswith(".py")]:
    sys.modules.pop(name, None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server
core, vault, attention, alerts, recaps, incidents, bulk, radio = server.core, server.vault, server.attention, server.alerts, server.recaps, server.incidents, server.bulk, server.radio
q, ring, PHRASE = core.q, core.ring, "correct horse battery"
AES, BOSS = "00112233445566778899aabbccddeeff0123456789abcdeffedcba9876543210", {"admin": True, "channels": None, "tgs": None, "keys": None, "perms": []}
SOUND = b"\x11\x22\x33\x44\x55\x66\x77\x08" * 2000


class Page:
    user, role, headers = {"id": "x"}, BOSS, {}
    for f in ("phrase_opens", "keys_moved", "file_name", "safe", "MOST"):
        locals()[f] = server.Handler.__dict__[f]
    server = types.SimpleNamespace(public=False)

    def __init__(self):
        self.wfile, self.code = io.BytesIO(), None

    def reply(self, r, *a, code=200, headers=()):
        self.sent, self.code = r, code

    def allowed(self, _):
        return True

    note = send_header = common = end_headers = send_response = lambda *a: None


def ask(name, *a, **b):
    getattr(server.Handler, name)(p := Page(), *(a or (b,)))
    return p


def wav():
    b = io.BytesIO()
    with wave.open(b, "wb") as f:
        f.setparams((1, 2, 8000, 0, "NONE", ""))
        f.writeframes(SOUND)
    return b.getvalue()


def disk(*words):
    data = b"".join(open(os.path.join(d, f), "rb").read() for d, _, fs in os.walk(core.DATA) for f in fs)
    return [w for w in words if w in data]


def reboot():
    shutil.rmtree(ring.shm)
    core.keys.clear()
    core.keys.update(ring.load())
    core.save_keys()


SECRET = (SOUND[:64], b"meet at the bridge", b"Bridge plan", b"Claude about the bridge")


class Sealed(unittest.TestCase):
    def setUp(self):
        radio.keys_changed = lambda: None
        self.out = []
        alerts.send = lambda *a, **k: self.out.append((a[0], a[1]))
        attention.since.clear(), attention.told.clear(), server.people.wrong.clear()
        core.settings["remind_hours"] = 4
        for f in ("keyring.json", "keys.json"):
            if os.path.exists(core.P(f)):
                os.remove(core.P(f))
        for t in ("calls", "texts", "recaps", "incidents", "incident_items"):
            q(f"DELETE FROM {t}")
        shutil.rmtree(core.REC), os.mkdir(core.REC), shutil.rmtree(ring.shm, ignore_errors=True)
        core.keys.clear()
        core.keys.update(ring.load())
        ask("key_add", kid="0A01", label="TAC", type="aes256", key=AES)
        for i, enc, said in ((1, 1, "meet at the bridge"), (2, 0, "good morning"), (3, 1, "")):
            open(os.path.join(core.REC, f"{i}.wav"), "wb").write(wav())
            os.utime(os.path.join(core.REC, f"{i}.wav"), (1000 + i, 1000 + i))
            q("INSERT INTO calls(id,uid,start,end,src,tgt,kind,enc,alg,kid,wav,ms) VALUES(?,?,?,?,7,101,'group',?,132,2561,?,2000)", i, str(i), 5000 + i, 5002 + i, enc, f"{i}.wav")
            q("INSERT INTO texts(call_id,at,text,words) VALUES(?,1,?,?)", i, said, json.dumps([[w, 0, 1] for w in said.split()]))
        q("INSERT INTO recaps(id,made,kind,start,end,title,text,calls) VALUES(1,1,'talk',5001,5002,'Bridge plan','They meet at the bridge.','[1,2]')")
        q("INSERT INTO recaps(id,made,kind,start,end,title,text,calls) VALUES(2,1,'talk',5002,5004,'Morning','Greetings.','[2]')")
        q("INSERT INTO incidents(id,name,made,by) VALUES(1,'Fire',1,'x')")
        q("INSERT INTO incident_items(incident,at,call_id,by,added) VALUES(1,5001,1,'x',1)")
        q("INSERT INTO incident_items(incident,at,by,added,text) VALUES(1,5002,'Claude',1,'Claude about the bridge')")

    def protect(self, mode="locked"):
        ask("keys_mode", mode=mode, passphrase=PHRASE)
        vault.step()

    def play(self, i):
        p = ask("wav", str(i), False)
        return p.sent if p.code == 200 else p.code

    def test_everything_about_encrypted_calls(self):
        self.assertEqual(disk(*SECRET), list(SECRET))
        for mode in ("locked", "memory"):
            with self.subTest(mode):
                self.setUp()
                self.protect(mode)
                self.assertEqual(disk(*SECRET[1:]), [])
                self.assertEqual([open(core.rec_path(f"{i}.wav"), "rb").read()[:4] for i in (1, 2, 3)], [b"CWSE", b"RIFF", b"CWSE"])
                self.assertEqual(os.stat(core.rec_path("1.wav")).st_mtime, 1001)
                self.assertEqual([r["sealed"] for r in q("SELECT sealed FROM calls ORDER BY id")], [1, 0, 1])
                self.assertFalse([f for f in os.listdir(core.REC) if f.endswith(".part")])
                self.readable()
                ask("keys_lock", None)
                self.shut()
                reboot()
                self.shut()
                ask("keys_unlock", passphrase=PHRASE)
                self.readable()
                ask("keys_mode", mode="open", current=PHRASE)
                self.assertTrue(os.path.exists(core.P("keyring.json")), "the key of the recordings stays until they are opened")
                reboot()
                self.readable()
                vault.step()
                self.readable()
                self.assertEqual((disk(*SECRET), os.path.exists(core.P("keyring.json")), q("SELECT COUNT(*) AS n FROM calls WHERE sealed")[0]["n"]), (list(SECRET), False, 0))

    def readable(self):
        self.assertEqual([self.play(i) for i in (1, 2, 3)], [wav()] * 3)
        w, a = server.call_filter({"say": ["bridge"]}, BOSS)
        self.assertEqual([r["id"] for r in q(f"SELECT id FROM calls WHERE {w}", *a)], [1])
        self.assertEqual(ask("words", {"id": ["1"]}).sent[0][0], "meet")
        self.assertEqual([r["title"] for r in recaps.listing(BOSS, 0, 9999)], ["Morning", "Bridge plan"])
        self.assertIn("Claude about the bridge", json.dumps(incidents.detail(1, BOSS)))
        with core.scratch() as f:
            incidents.package(f, 1, BOSS, str)
            f.seek(0)
            self.assertIn(b"meet at the bridge", b"".join(zipfile.ZipFile(f).read(n) for n in zipfile.ZipFile(f).namelist()))
        out = []
        self.assertEqual(bulk.package(out.append, {}, BOSS, core.names(), str), 3)
        z = zipfile.ZipFile(io.BytesIO(b"".join(out)))
        self.assertEqual({z.read(n) for n in z.namelist() if n.endswith(".wav")}, {wav()})
        both = ask("conversation", {"ids": ["1,2"]}).wfile.getvalue()
        self.assertEqual((both[:4], both.count(SOUND)), (b"RIFF", 2))

    def shut(self):
        self.assertEqual(disk(*SECRET[1:]), [])
        self.assertEqual([x if isinstance(x, int) else len(x) for x in map(self.play, (1, 2, 3))], [423, len(wav()), 423])
        self.assertEqual(ask("words", {"id": ["1"]}).sent, [])
        self.assertEqual([r["title"] for r in recaps.listing(BOSS, 0, 9999)], ["Morning", "Locked recap"])
        self.assertNotIn("bridge", json.dumps(incidents.detail(1, BOSS)))
        self.assertEqual((ask("conversation", {"ids": ["1,2"]}).code, ask("bulk_zip", {}).code), (423, 423))
        self.assertEqual(ask("conversation", {"ids": ["2"]}).wfile.getvalue().count(SOUND), 1)
        with self.assertRaises(core.Bad), core.scratch() as f:
            incidents.package(f, 1, BOSS, str)

    def test_new_calls_never_touch_the_disk(self):
        self.protect()
        cls = next(v for v in vars(radio).values() if isinstance(v, type) and hasattr(v, "catch"))
        c = cls.__new__(cls)
        c.id, c.dir, c.mode = 1, core.REC, "p25"
        self.assertTrue(c.catch.startswith(ring.shm))
        for name, enc in (("a.wav", 1), ("b.wav", 0)):
            open(os.path.join(c.catch, name), "wb").write(wav())
            self.assertEqual(c.store(name, enc), (name, enc))
        self.assertEqual((open(core.rec_path("a.wav"), "rb").read()[:4], open(core.rec_path("b.wav"), "rb").read(), os.listdir(c.catch)), (b"CWSE", wav(), []))
        self.assertEqual(c.store("gone.wav", 1), (None, 0))
        self.assertEqual(core.hide("x", 0), "x")
        open(os.path.join(c.catch, "late.wav"), "wb").write(wav())
        ask("keys_lock", None)
        self.assertEqual((c.store("late.wav", 1), os.listdir(c.catch), core.rec_path("late.wav")), ((None, 0), [], None))
        c.mode = "analog"
        self.assertEqual(c.catch, core.REC)

    def test_transcripts_wait_for_the_unlock(self):
        self.protect()
        t = server.transcribe
        q("UPDATE texts SET text=NULL")
        r = q("SELECT id,uid,start,ms,enc FROM calls WHERE id=1")[0]
        ask("keys_lock", None)
        self.assertEqual(t.waiting()["id"], 2)
        t.finished(r, [["secret", 0, 1]], 1, False, 0)
        self.assertIsNone(q("SELECT text FROM texts WHERE call_id=1")[0]["text"])
        ask("keys_unlock", passphrase=PHRASE)
        t.finished(r, [["secret", 0, 1]], 1, False, 0)
        self.assertEqual((q("SELECT clear(text) AS t FROM texts WHERE call_id=1")[0]["t"], disk(b"secret")), ("secret", []))

    def test_a_download_leaves_no_trace(self):
        self.protect()
        with core.scratch() as f:
            f.write(b"plain words" * 10), f.seek(3), f.write(b"XY"), f.seek(0)
            f.f.seek(0)
            self.assertNotIn(b"plain", f.f.read())
            self.assertEqual(f.read(11), b"plaXY words")
            self.assertEqual((f.seek(0, 2), f.seek(-5, 1), f.read()), (110, 105, b"words"))

    def test_lost_passphrase_and_foreign_backup(self):
        self.protect()
        mine = {"files": {"keyring.json": {"vault_id": ring.vault_id}}}
        vault.fits(mine), vault.fits({"files": {}})
        with self.assertRaises(core.Bad):
            vault.fits({"files": {"keyring.json": {"vault_id": "0" * 16}}})
        ask("keys_lock", None)
        ask("keys_reset", None)
        self.assertEqual((sorted(os.listdir(core.REC)), ring.mode, core.keys), (["2.wav"], "open", {}))
        self.assertEqual([(r["id"], r["wav"]) for r in q("SELECT id,wav FROM calls ORDER BY id")], [(1, None), (2, "2.wav"), (3, None)])
        self.assertEqual([r["title"] for r in recaps.listing(BOSS, 0, 9999)], ["Morning"])

    def test_a_full_disk(self):
        ask("keys_mode", mode="locked", passphrase=PHRASE)
        real, core_rec = vault.swap, open(core.rec_path("1.wav"), "rb").read()
        vault.swap = lambda *a: (_ for _ in ()).throw(OSError(28, "full"))
        try:
            with self.assertRaises(OSError):
                vault.step()
        finally:
            vault.swap = real
        self.assertEqual((self.play(1), q("SELECT sealed FROM calls WHERE id=1")[0]["sealed"]), (core_rec, 0))

    def test_somebody_is_told(self):
        self.assertEqual(attention.shown(), [])
        self.protect()
        ask("keys_lock", None)
        now = time.time()
        q("INSERT INTO calls(uid,start,end,src,tgt,kind,enc,alg,kid) VALUES('m',?,?,7,101,'group',1,132,2561)", int(now) + 5, int(now) + 6)
        x = attention.shown()[0]
        self.assertEqual((x["what"], x["page"], "1 encrypted call missed" in x["text"]), ("locked", "keys", True))
        attention.tick(now + 60), attention.tick(now + 4 * 3600 + 60), attention.tick(now + 4 * 3600 + 90)
        self.assertEqual(self.out, [("action", "Action needed: The encryption keys are locked"), ("action", "Still waiting: The encryption keys are locked")])
        core.settings["remind_hours"] = 0
        attention.tick(now + 90 * 3600)
        self.assertEqual(len(self.out), 2)
        ask("keys_unlock", passphrase=PHRASE)
        self.assertEqual((self.out[2:], attention.shown()), ([("action", "The encryption keys are unlocked")], []))

    def test_memory_only_asks_for_both(self):
        self.protect("memory")
        ask("keys_lock", None)
        ask("keys_unlock", passphrase=PHRASE)
        self.assertEqual([x["what"] for x in attention.shown()], ["empty"])
        ask("key_add", kid="0A01", label="TAC", type="aes256", key=AES, replace="0A01")
        attention.tick()
        self.assertEqual([t for _, t in self.out][-2:], ["Action needed: 1 encryption key has to be entered again", "The encryption keys are back"])

    def test_keys_sent_over_the_air_are_not_logged(self):
        """The decoder prints a data packet after decrypting it, if it has the key for that."""
        sg, tek = server.signaling, "A1B2C3D4E5F60718293A4B5C6D7E8F90"
        head = lambda sap, fmt=0x15: bytes([0x40 | fmt | 0x20, 0xC0 | sap, 0]) + (7001).to_bytes(3, "big") + bytes([0x83, 0, 0, 0, 0, 0])
        es, ext = bytes(9) + bytes([0x84, 0x0A, 0x01, 0xC0 | 41]), bytes([0, 0xC0 | 1]) + bytes(10)
        packets = {40: head(40), 41: head(41), 1: head(1) + es, 31: head(31) + ext + es, 4: head(4), 0: head(0), 48: head(48), 63: head(63), 17: head(17)}
        cls = next(v for v in vars(radio).values() if isinstance(v, type) and hasattr(v, "catch"))
        c = cls.__new__(cls)
        c.id, c.recent, c.nac, c.site, c.c = 1, {}, 0x293, 0, {"nac": ""}
        q("DELETE FROM frames")
        for sap, p in packets.items():
            for word in ("CW-PDU", "CW-BADPDU"):
                self.assertTrue(c.on_line(f"{word} {p.hex().upper()}{tek}"))
        rows = q("SELECT title,raw,crc FROM frames ORDER BY id")
        self.assertEqual((len(rows), {len(r["raw"]) for r in rows}), (18, {24}))
        self.assertEqual([r["title"].split(" packet")[0] for r in rows if r["crc"]][:4], ["Key management (OTAR)"] + ["Encrypted key management (OTAR)"] * 3)
        self.assertEqual(rows[0]["raw"], head(40).hex().upper())
        self.assertEqual(disk(tek.encode(), bytes.fromhex(tek)), [])
        self.assertIn(tek, sg.decode(f"CW-PDU {head(61).hex().upper()}{tek}")["raw"], "trunking messages stay whole")
        q("INSERT INTO frames(at,last,chan,kind,sig,title,raw) VALUES(1,1,1,'PDU','data','x',?)", head(40).hex().upper() + tek)
        self.assertEqual(disk(tek.encode()), [tek.encode()])
        core.forget_packets()
        self.assertEqual((disk(tek.encode()), q("SELECT raw FROM frames ORDER BY id DESC LIMIT 1")[0]["raw"]), ([], head(40).hex().upper()))

    def test_who_hears_about_it(self):
        self.assertIn("action", alerts.EVENTS)
        json.dump([{"id": "a", "kind": "ntfy", "events": ["health"]}, {"id": "b", "kind": "ntfy", "events": ["tone"]}, {"id": "c", "kind": "ntfy", "v": 2, "events": ["health"]}], open(core.P("alerts.json"), "w"))
        import importlib
        try:
            self.assertEqual([("action" in p["events"]) for p in importlib.reload(alerts).places], [True, False, False])
        finally:
            os.remove(core.P("alerts.json"))
            importlib.reload(alerts)


if __name__ == "__main__":
    unittest.main()
