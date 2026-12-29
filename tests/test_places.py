"""Run with: python3 -m unittest discover tests"""
import os, sys, tempfile, time, unittest

os.environ["CONVWATCH_DATA"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
for name in ("core", "users", "alerts", "incidents", "bulk", "radio", "audit", "server", "reports", "transcribe", "recaps", "mqtt", "offload", "health", "backup", "passkeys"):
    sys.modules.pop(name, None)  # another test file may have loaded these with its own empty folder

import collections
import core, radio, server, users

ADMIN = {"admin": True, "perms": list(users.PERMS), "channels": None, "tgs": None, "keys": None}
OTHER = {"perms": ["locations", "recordings", "clear"], "channels": None, "tgs": [200], "keys": None}


class Places(unittest.TestCase):
    def setUp(self):
        core.q("DELETE FROM calls")
        core.q("DELETE FROM places")
        self.r = radio.Channel.__new__(radio.Channel)
        self.r.id, self.r.nac, self.r.freq, self.r.errs, self.r.starts, self.r.recent = 1, None, 453125000, collections.deque(), {}, {}
        self.now = int(time.time())

    def report(self, lat, lon, src=4001):
        self.r.on_message({"type": "position", "source_id": src, "lat": lat, "lon": lon})

    def event(self, pos=None, push=1, src=4001, category=2, ago=0):
        self.r.on_message({"type": "event", "row": {"category": category, "ring": "7", "slot": 0, "push": push, "source_id": src, "target_id": 100,
                           "event_time": self.now - ago, "event_start_time": self.now - ago - 3, "event": "", **({"pos": {"lat": pos[0], "lon": pos[1]}} if pos else {})}})

    def seen(self, role=ADMIN):
        got = []
        h = server.Handler.__new__(server.Handler)
        h.role, h.reply = role, got.extend
        h.locations({})
        return [(r["lat"], r["lon"]) for r in reversed(got)]

    def test_one_call_keeps_every_position(self):
        for i in range(4):
            self.report(35 + i / 100, -97)
        self.event((35.03, -97))
        self.assertEqual(self.seen(), [(35.0, -97), (35.01, -97), (35.02, -97), (35.03, -97)])

    def test_a_row_sent_again_adds_to_the_trail(self):
        self.event((35, -97), category=3)
        self.event((35.01, -97), category=3)
        self.event(category=3)  # an update without a position does not erase it
        self.assertEqual(self.seen(), [(35, -97), (35.01, -97)])
        self.assertEqual(core.q("SELECT lat FROM calls")[0]["lat"], 35.01)

    def test_older_calls_still_show(self):
        core.q("INSERT INTO calls(uid,start,end,src,tgt,kind,lat,lon) VALUES('old',?,?,4001,100,'group',34.9,-97)", self.now - 600, self.now - 598)
        self.event((35, -97))
        self.assertEqual(self.seen(), [(34.9, -97), (35, -97)])

    def test_limits_and_deleting_follow_the_call(self):
        self.report(35, -97)
        self.report(36, -97, src=0)  # no known sender
        self.assertEqual(self.seen(), [])  # shown once the call it belongs to is known
        self.event((35, -97))
        self.assertEqual((len(self.seen()), self.seen(OTHER)), (1, []))
        core.q("DELETE FROM calls")
        self.assertEqual(core.q("SELECT COUNT(*) AS n FROM places WHERE call_id IS NOT NULL")[0]["n"], 0)


if __name__ == "__main__":
    unittest.main()
