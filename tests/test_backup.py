import base64, os, sys, tempfile, unittest

os.environ.setdefault("CONVWATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import alerts, backup, core


class Backup(unittest.TestCase):
    def test_round_trip_and_wrong_passphrase(self):
        raw = backup.make("a long passphrase", "test")
        text = base64.b64encode(raw).decode()
        self.assertEqual(backup.read(text, "a long passphrase")["version"], "test")
        for file, phrase in ((text, "a wrong passphrase"), (base64.b64encode(raw[:-1] + bytes([raw[-1] ^ 1])).decode(), "a long passphrase"), ("bm90IGE=", "x")):
            with self.assertRaises(core.Bad):
                backup.read(file, phrase)

    def test_short_passphrase_and_no_administrator(self):
        with self.assertRaises(core.Bad):
            backup.make("short", "")
        with self.assertRaises(core.Bad):
            backup.check({"files": {"users.json": {"users": []}}}, ["users"])

    def test_keywords(self):
        core.settings["keywords"] = ["mayday", "evac*", "10-33", "Main Street"]
        for text, want in (("Mayday, mayday!", ["mayday"]), ("we are evacuating", ["evac*"]), ("traffic 1033", ["10-33"]), ("110-33 maydays", []), ("2nd and main street", ["Main Street"])):
            self.assertEqual(alerts.keywords_in(text), want)


if __name__ == "__main__":
    unittest.main()
