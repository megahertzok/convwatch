"""Run with: python3 -m unittest discover tests"""
import io, os, sys, tempfile, time, unittest, wave, zipfile

DATA = tempfile.mkdtemp()
os.environ["CONVWATCH_DATA"] = DATA
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
for name in ("core", "users", "alerts", "incidents", "bulk", "radio", "audit", "server", "reports", "transcribe", "recaps", "mqtt", "offload", "health", "backup", "passkeys"):
    sys.modules.pop(name, None)  # another test file may have loaded these with its own empty folder

import core, bulk, server
import users

ADMIN = {"admin": True, "perms": list(users.PERMS), "channels": None, "tgs": None, "keys": None}
LIMITED = {"perms": ["recordings", "clear"], "channels": None, "tgs": [100], "keys": None}


def call(i, src, tgt=100, chan=1, start=1000, proto="DMR", private=0, audio=True, keep=0):
    wav = None
    if audio:
        wav = f"{i}.wav"
        with wave.open(os.path.join(core.REC, wav), "wb") as f:
            f.setnchannels(1), f.setsampwidth(2), f.setframerate(8000), f.writeframes(bytes(1600))
    core.q("INSERT INTO calls(id,uid,start,end,src,tgt,kind,proto,chan,wav,ms,to_radio,keep) VALUES(?,?,?,?,?,?,?,?,?,?,100,?,?)",
           i, str(i), start, start + 1, src, tgt, "private" if private else "group", proto, chan, wav, private, keep)


def left():
    return [r["id"] for r in core.q("SELECT id FROM calls WHERE wav IS NOT NULL ORDER BY id")]


class Bulk(unittest.TestCase):
    def setUp(self):
        for t in ("calls", "names", "names2", "dropped", "texts", "incident_items"):
            core.q(f"DELETE FROM {t}")
        for f in os.listdir(core.REC):
            os.remove(os.path.join(core.REC, f))
        core.settings["watch"] = {}
        core.settings["channels"] = [{**core.CHANNEL, "id": 1, "name": "Ham/../DMR"}, {**core.CHANNEL, "id": 2, "name": "Fire"}]
        call(1, 11), call(2, 11, tgt=200), call(3, 12, start=5000), call(4, 13, chan=2), call(5, 14, tgt=11, private=1)
        call(6, 0x11, proto="Analog", tgt=0), call(7, 11, keep=1), call(8, 11, audio=False), call(9, 12)
        core.q("INSERT INTO incident_items(incident,at,call_id) VALUES(1,1,9)")
        core.q("INSERT INTO names VALUES('radio',12,'Engine 1')")
        core.q("INSERT INTO names VALUES('radio',13,'Engine 10')")

    def gone(self, f, log=False, role=ADMIN):
        n = bulk.count(f, role)
        bulk.delete({**f, "upto": n["upto"]}, role, log)
        return sorted(set(range(1, 10)) - {8} - set(left()))

    def test_everything_but_kept_and_incidents(self):
        n = bulk.count({}, ADMIN)
        self.assertEqual((n["recordings"], n["held"], n["calls"]), (8, 2, 7))
        self.assertEqual(self.gone({}), [1, 2, 3, 4, 5, 6])
        self.assertEqual(sorted(os.listdir(core.REC)), ["7.wav", "9.wav"])
        self.assertEqual(core.q("SELECT COUNT(*) AS n FROM calls")[0]["n"], 9)  # the log itself stays

    def test_one_radio_is_exact(self):
        self.assertEqual(self.gone({"radio": "11"}), [1, 2])  # not 0x11, not the private call to 11
        self.assertEqual(self.gone({"radio": "MDC 11"}), [1, 2, 6])
        self.assertEqual(self.gone({"radio": "engine 1"}), [1, 2, 3, 6])  # not Engine 10
        with self.assertRaises(core.Bad):
            bulk.count({"radio": "Engine"}, ADMIN)

    def test_channel_talkgroup_and_time(self):
        self.assertEqual(self.gone({"chan": "2"}), [4])
        self.assertEqual(self.gone({"tg": "200"}), [2, 4])
        self.assertEqual(self.gone({"from": "4000", "to": "6000"}), [2, 3, 4])

    def test_nothing_that_was_not_counted(self):
        n = bulk.count({}, ADMIN)
        call(50, 11)
        bulk.delete({"upto": n["upto"]}, ADMIN)
        self.assertIn(50, left())
        for bad in ({}, {"upto": ""}, {"upto": "9", "chan": "x"}):
            with self.assertRaises(core.Bad):
                bulk.delete(bad, ADMIN)

    def test_with_the_log(self):
        self.gone({"radio": "11"}, True)
        self.assertEqual([r["id"] for r in core.q("SELECT id FROM calls WHERE src=11")], [7])

    def test_a_role_only_reaches_its_own(self):
        self.assertEqual(self.gone({}, role=LIMITED), [1, 3, 4, 6])

    def test_zip(self):
        out = io.BytesIO()
        n = core.names()
        self.assertEqual(bulk.package(out.write, {}, LIMITED, n, server.Handler.safe), 6)
        with zipfile.ZipFile(out) as z:
            self.assertIsNone(z.testzip())
            names = z.namelist()
        self.assertEqual(len(names), 7)
        self.assertFalse([x for x in names if ".." in x or x.startswith("/")])
        self.assertTrue(any("Engine 1 to 100 3.wav" in x for x in names))


class Listed(unittest.TestCase):
    def setUp(self):
        Bulk.setUp(self)
        self.h = server.Handler.__new__(server.Handler)
        self.h.role = ADMIN

    def ids(self):
        return sorted(r["id"] for r in self.h.ids("radio", "src", "AND proto!='Analog'"))

    def test_switch_per_channel_and_talkgroup(self):
        self.assertEqual(self.ids(), [11, 12, 13, 14])
        core.settings["watch"] = {"1": {"skip": True, "tgs": {}}}
        self.assertEqual(self.ids(), [12, 13])  # 12 has a name, 13 is on the other channel
        core.settings["watch"] = {"1": {"skip": True, "tgs": {"200": {"skip": False}}}}
        self.assertEqual(self.ids(), [11, 12, 13])
        core.settings["watch"] = {"1": {"skip": False, "tgs": {"200": {"skip": True}}}}
        self.assertEqual(self.ids(), [11, 12, 13, 14])  # 11 was also heard on talkgroup 100

    def test_removed_until_heard_again(self):
        bulk.drop("radio", [11, 12], False)
        self.assertEqual(self.ids(), [13, 14])
        self.assertNotIn(12, core.names()["radio"])
        call(60, 11, start=int(time.time()) + 5)
        self.assertEqual(self.ids(), [11, 13, 14])

    def test_removed_for_good_and_put_back(self):
        bulk.drop("radio", [11], True)
        call(60, 11, start=int(time.time()) + 5)
        self.assertEqual(self.ids(), [12, 13, 14])
        bulk.undrop("radio", [11])
        self.assertEqual(self.ids(), [11, 12, 13, 14])


class Interface(unittest.TestCase):
    def test_classic_until_a_person_opts_in(self):
        people = server.people
        for u in ("Ann", "Bo"):
            people.save_user({"name": u, "role": "admin", "password": "long enough"})
        ann, bo = people.named("Ann")["id"], people.named("Bo")["id"]
        people.set_style(ann, "new")
        people.save_user({"id": ann, "name": "AnnB", "role": "admin"})  # an edit by an administrator keeps it
        self.assertEqual([people.get(x).get("style", "classic") for x in (ann, bo)], ["new", "classic"])
        with self.assertRaises(core.Bad):
            people.set_style(ann, "other")
        self.assertNotIn("style", server.look())

    def test_every_page_file_is_there(self):
        for name, _ in server.Handler.STATIC.values():
            self.assertTrue(os.path.isfile(os.path.join(server.APP, "web", name)), name)


if __name__ == "__main__":
    unittest.main()
