"""One save for every channel on the Watch and Transcripts pages."""
import array, os, sys, tempfile, time, unittest, wave

os.environ["CONVWATCH_DATA"] = tempfile.mkdtemp()
for name in [os.path.splitext(f)[0] for f in os.listdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) if f.endswith(".py")]:
    sys.modules.pop(name, None)  # another test file may have loaded these with its own empty folder
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server
core = server.core


class OneSave(unittest.TestCase):
    def setUp(self):
        core.settings["channels"] = [{**core.CHANNEL, "id": i, "name": f"C{i}"} for i in (1, 2)]
        core.settings["watch"] = {"1": server.alerts.clean_watch({"text": True}), "9": server.alerts.clean_watch({"text": True})}
        core.settings["keywords"] = ["mayday"]

    def save(self, b):
        class Page:
            reply = lambda self, r: setattr(self, "sent", r)
        server.Handler.save_watch(page := Page(), b)
        return page.sent

    def test_all_channels_at_once(self):
        s = self.save({"rules": {"1": {"enc": "enc", "tgs": {"100": {"enc": "clear"}}}, "2": {"quiet": 6}, "7": {"text": True}}, "keywords": ["evac*"], "department": "no"})
        self.assertEqual((s["watch"]["1"]["enc"], s["watch"]["1"]["tgs"], s["watch"]["2"]["quiet"], s["keywords"]), ("enc", {"100": {"enc": "clear"}}, 6, ["evac*"]))
        self.assertEqual(sorted(s["watch"]), ["1", "2"], "rules only for channels that exist")
        self.assertNotEqual(s["department"], "no")

    def test_nothing_is_saved_when_one_part_is_wrong(self):
        for bad in ({"rules": {"1": {"enc": "enc"}, "2": {"quiet": 9999}}}, {"rules": {"1": {"enc": "enc"}}, "speech_model": "huge"}):
            with self.assertRaises(core.Bad):
                self.save(bad)
            self.assertEqual((core.settings["watch"]["1"]["enc"], core.settings["watch"]["1"]["text"]), ("", True))

    def test_one_channel_the_old_way(self):
        s = self.save({"chan": 2, "rule": {"text": True}})
        self.assertTrue(s["watch"]["1"]["text"] and s["watch"]["2"]["text"])


class Noise(unittest.TestCase):
    """The filter itself is replaced by a program that makes everything half as loud."""
    def setUp(self):
        self.n = server.noise
        core.settings["channels"] = [{**core.CHANNEL, "id": 1, "mode": "am"}, {**core.CHANNEL, "id": 2, "mode": "am"}, {**core.CHANNEL, "id": 3, "mode": "p25"}]
        core.settings["watch"] = {str(i): server.alerts.clean_watch({"clean": i != 2}) for i in (1, 2, 3)}
        core.q("DELETE FROM calls")
        self.tool = os.path.join(core.DATA, "half")
        with open(self.tool, "w") as f:
            f.write("#!/usr/bin/env python3\nimport array,sys\nx=array.array('h',sys.stdin.buffer.read())\nsys.stdout.buffer.write(array.array('h',(v//2 for v in x)).tobytes())\n")
        os.chmod(self.tool, 0o700)

    def call(self, i, chan=1, kind="analog", ago=5, ms=2000):
        name = f"n{i}.wav"
        with wave.open(os.path.join(core.REC, name), "wb") as f:
            f.setnchannels(1), f.setsampwidth(2), f.setframerate(8000), f.writeframes(array.array("h", [i * 10] * 16000).tobytes())
        core.q("INSERT INTO calls(id,uid,start,end,src,tgt,kind,chan,wav,ms) VALUES(?,?,?,?,0,0,?,?,?,?)", i, f"n{i}", int(time.time()) - ago, int(time.time()), kind, chan, name, ms)
        return name

    def test_only_ticked_analog_recordings(self):
        for i, more in enumerate(({}, {"chan": 2}, {"chan": 3}, {"kind": "voice"}, {"ago": 90000}, {"ms": 10 ** 7}), 1):
            self.call(i, **more)
        self.assertEqual([r["id"] for r in self.n.waiting()], [1])

    def test_copy_is_made_and_goes_with_the_original(self):
        name = self.call(7)
        self.n.one(self.n.waiting()[0], self.tool)
        self.assertEqual((set(array.array("h", core.plain_audio(core.clean_path(name)))), len(core.plain_audio(core.clean_path(name)))), ({35}, 32000))
        self.assertEqual(set(array.array("h", core.plain_audio(core.rec_path(name)))), {70}, "the original is not touched")
        self.assertEqual((self.n.waiting(), core.q("SELECT clean FROM calls")[0]["clean"]), ([], 1))
        server.remove_wav(name)
        self.assertFalse(os.path.exists(core.clean_path(name)))

    def test_a_failure_does_not_repeat_or_leave_a_copy(self):
        name = self.call(8)
        self.n.one(self.n.waiting()[0], "/bin/false")
        self.assertEqual((self.n.waiting(), os.path.exists(core.clean_path(name))), ([], False))

    def test_leftover_copy_is_swept(self):
        self.n.save(self.call(9), bytes(100))
        os.remove(os.path.join(core.REC, "n9.wav"))
        os.utime(core.clean_path("n9.wav"), (1, 1))
        self.n.swept = 0
        self.n.sweep()
        self.assertFalse(os.path.exists(core.clean_path("n9.wav")))

    def test_not_a_talkgroup_rule(self):
        self.assertEqual(server.alerts.clean_watch({"clean": 1, "tgs": {"5": {"clean": True}}})["tgs"], {})


class Earlier(unittest.TestCase):
    def setUp(self):
        core.q("DELETE FROM calls"); core.q("DELETE FROM texts")
        core.settings["channels"] = [{**core.CHANNEL, "id": i, "name": f"C{i}"} for i in (1, 2)]
        core.settings["watch"] = {"1": server.alerts.clean_watch({"text": True, "tgs": {"7": {"text": False}}}), "2": server.alerts.clean_watch({"tgs": {"8": {"text": True}}})}
        self.now = int(time.time())

    def call(self, i, ago, chan=1, tgt=5, wav="x.wav"):
        core.q("INSERT INTO calls(id,uid,start,end,src,tgt,kind,wav,ms,chan,proto) VALUES(?,?,?,?,9,?,'group',?,2000,?,'P25')", i, f"u{i}", self.now - ago, self.now - ago + 2, tgt, wav, chan)

    def test_only_what_the_rules_want(self):
        for a in ((1, 1800), (2, 7200), (3, 7200, 1, 7), (4, 7200, 2, 5), (5, 7200, 2, 8), (6, 7200, 1, 5, None), (7, 90000)):
            self.call(*a)
        core.q("INSERT INTO texts(call_id,at,text) VALUES(1,?,'had')", self.now)
        t = server.transcribe
        self.assertEqual([r["id"] for r in t.earlier(24)], [2, 5])
        self.assertEqual(t.count_earlier(48)["calls"], 3)
        self.assertEqual((t.add_earlier(48), t.count_earlier(48)["calls"]), (3, 0), "asking twice adds nothing")
        self.assertEqual(core.q("SELECT text FROM texts WHERE call_id=1")[0]["text"], "had")

    def test_new_calls_first_and_never_given_up(self):
        t = server.transcribe
        self.call(1, 7200), self.call(2, 7000)
        t.add_earlier(24)
        core.q("UPDATE texts SET at=?", self.now + 50)
        self.call(3, 10); t.add(3)
        order = []
        while r := t.waiting():
            order.append(r["id"]); core.q("UPDATE texts SET text='' WHERE call_id=?", r["id"])
        self.assertEqual(order, [3, 2, 1])
        s = t.status({"admin": True})
        self.assertEqual((s["earlier"], s["oldest"]), (0, None))
        core.q("UPDATE texts SET text=NULL"); s = t.status({"admin": True})
        self.assertEqual((s["waiting"], s["earlier"], s["oldest"], [r["id"] for r in s["queue"]]), (3, 2, self.now - 10, [3, 2, 1]))

    def test_estimate(self):
        t = server.transcribe
        for i in range(1, 11):
            self.call(i, 7200)
        t.state["speed"] = None
        self.assertEqual((t.count_earlier(24)["work"], t.count_earlier(24)["audio"]), (None, 20))
        try:
            t.timed(6, 2)
            self.assertEqual(t.count_earlier(24)["work"], 60)
            self.call(20, 60); core.q("UPDATE calls SET ms=600000 WHERE id=20"); t.add(20)  # ten minutes of new calls in an hour, at 3 to 1, take half its time
            self.assertEqual(t.count_earlier(24)["work"], 120)
            core.q("UPDATE calls SET ms=1200000 WHERE id=20")
            self.assertEqual((t.count_earlier(24)["work"], t.count_earlier(24)["slow"]), (None, True))
            old, core.settings["speech_model"] = core.settings["speech_model"], "tiny"
            t.timed(1, 2)
            self.assertEqual(t.state["speed"], .5, "another model starts from nothing")
            core.settings["speech_model"] = old
        finally:
            t.state["speed"], t.writer = None, None

    def test_old_calls_send_nothing_and_hold_nothing_back(self):
        a, sent = server.alerts, []
        core.settings["keywords"], core.settings["watch"]["1"]["unknown"] = ["mayday"], True
        self.call(1, 7200), self.call(2, 10)
        send, a.send = a.send, lambda *x, **k: sent.append((x[0], x[1]))
        a.told.clear()
        try:
            for i in (1, 2):
                core.q("INSERT INTO texts(call_id,at,text) VALUES(?,?,'mayday')", i, self.now); a.check_call(f"u{i}")
                self.assertEqual(sorted(x[0] for x in sent), [[], ["keyword", "unknown"]][i - 1])
        finally:
            a.send = send
        self.assertIn("keyword", core.q("SELECT flags FROM calls WHERE id=1")[0]["flags"])


if __name__ == "__main__":
    unittest.main()
