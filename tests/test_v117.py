"""One save for every channel on the Watch and Transcripts pages."""
import os, sys, tempfile, unittest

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


if __name__ == "__main__":
    unittest.main()
