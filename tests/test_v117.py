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


if __name__ == "__main__":
    unittest.main()
