import os, sys, tempfile, time, unittest

os.environ.setdefault("CONVWATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core, recaps


class Recaps(unittest.TestCase):
    def setUp(self):
        recaps.conf.update(recaps.DEFAULTS, on=True, key="k", budget=10.0)
        core.q("DELETE FROM claude_use")
        core.q("DELETE FROM calls")
        core.q("DELETE FROM texts")

    def test_off_by_default(self):
        self.assertFalse(recaps.DEFAULTS["on"])
        core.settings["watch"] = {}
        self.assertFalse(recaps.wants(1, 100))

    def test_month_starts_on_the_chosen_day(self):
        at = lambda *a: time.mktime((*a, 12, 0, 0, 0, 0, -1))
        recaps.conf["day"] = 31
        for now, lo, hi in (((2027, 2, 27), (2027, 1, 31), (2027, 2, 28)), ((2027, 2, 28), (2027, 2, 28), (2027, 3, 31)), ((2027, 1, 5), (2026, 12, 31), (2027, 1, 31))):
            self.assertEqual([time.localtime(t)[:3] for t in recaps.period(at(*now))], [lo, hi])

    def test_never_past_the_limit(self):
        core.q("INSERT INTO claude_use(at,cost,input,output) VALUES(?,9.9999,1,1)", int(time.time()))
        recaps.URL = "http://127.0.0.1:9/"  # nothing may even try
        with self.assertRaises(recaps.Later) as e:
            recaps.ask("s", "t")
        self.assertIn("monthly limit", str(e.exception))

    def test_only_switched_on_traffic_goes_out(self):
        core.settings["watch"] = {"1": {"recap": True, "tgs": {"200": {"recap": False}}}, "2": {"tgs": {"300": {"recap": True}}}}
        for i, (chan, tgt, enc) in enumerate(((1, 100, 0), (1, 200, 0), (2, 300, 0), (2, 301, 0), (1, 100, 1)), 1):
            core.q("INSERT INTO calls(id,uid,start,end,chan,tgt,kind,enc,ms,wav) VALUES(?,?,?,?,?,?,'group',?,1000,'x')", i, f"r{i}", 1000 + i, 1001 + i, chan, tgt, enc)
            core.q("INSERT INTO texts(call_id,at,text,words) VALUES(?,?,?,'[]')", i, 1, f"words{i}")
        self.assertEqual([r["id"] for r in recaps.transcript([1, 2, 3, 4, 5])[1]], [1, 3])
        recaps.conf["encrypted"] = True
        self.assertEqual([r["id"] for r in recaps.transcript([1, 2, 3, 4, 5])[1]], [1, 3, 5])


if __name__ == "__main__":
    unittest.main()
