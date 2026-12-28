import os, sys, tempfile, time, unittest

os.environ.setdefault("CONVWATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core, health


class Health(unittest.TestCase):
    def setUp(self):
        core.q("DELETE FROM health")
        health.fresh.clear()
        health.now.update(cpu=5, mem=20, temp=40, free=50e9, size=100e9, ram_free=3e9)

    def fill(self, **k):
        health.now.update(k)
        health.fresh.extend([dict(health.now)] * 40)

    def test_warnings(self):
        what = lambda have=(): {x["what"] for x in health.judge(set(have))} - {"power"}
        self.fill()
        self.assertEqual(what(), set())
        self.fill(cpu=99, mem=95, temp=82, free=1e9)
        self.fill()
        self.assertEqual(what(), {"cpu", "mem", "temp", "disk"})
        health.fresh.clear()
        self.fill(cpu=50, mem=50, temp=77, free=6e9)
        self.assertEqual(what(), set())
        self.assertEqual(what(["temp", "disk"]), {"temp", "disk"})  # not over until it is clearly better

    def test_a_short_burst_is_not_a_warning(self):
        health.fresh.extend([{"cpu": 100, "mem": 20}] * 5)
        self.assertEqual({x["what"] for x in health.judge(set())} - {"power"}, set())

    def test_old_minutes_become_quarter_hours(self):
        t = int(time.time()) // 60 * 60
        for i in range(0, 4 * 1440, 1):
            core.db.execute("INSERT INTO health VALUES(?,?,?,20,30,1,1,NULL)", (t - i * 60, i % 10, 50))
        core.q("INSERT INTO health VALUES(?,1,1,1,1,1,1,1)", t - 100 * 86400)
        health.thin(t)
        n = core.q("SELECT COUNT(*) AS n, MIN(at) AS lo FROM health")[0]
        self.assertTrue(2880 + 180 <= n["n"] <= 2880 + 210 and n["lo"] > t - 5 * 86400, n)
        health.thin(t)  # again, nothing changes
        self.assertEqual(core.q("SELECT COUNT(*) AS n FROM health")[0]["n"], n["n"])
        h = health.history(168)
        self.assertLessEqual(len(h["rows"]), 250)
        self.assertEqual(h["rows"][5][2], 50)
        self.assertIsNone(h["rows"][5][7])


if __name__ == "__main__":
    unittest.main()
