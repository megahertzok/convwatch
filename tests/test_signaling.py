"""Run with: python3 -m unittest discover tests"""
import os, sqlite3, sys, tempfile, time, unittest

DATA = tempfile.mkdtemp()
os.environ["CONVWATCH_DATA"] = DATA
for name in ("core", "radio"):  # another test file may have loaded these with its own empty folder
    sys.modules.pop(name, None)
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

# A database from before the signaling log existed, holding the message the way it used to be stored.
old = sqlite3.connect(os.path.join(DATA, "calls.db"))
old.execute("""CREATE TABLE calls(id INTEGER PRIMARY KEY, uid TEXT UNIQUE, start INTEGER, end INTEGER, src INTEGER, tgt INTEGER, kind TEXT,
  emergency INTEGER DEFAULT 0, enc INTEGER DEFAULT 0, alg INTEGER, kid INTEGER, nac INTEGER, freq INTEGER, talker TEXT DEFAULT '',
  detail TEXT DEFAULT '', wav TEXT, ms INTEGER, proto TEXT DEFAULT 'P25', slot INTEGER, cc INTEGER, tone TEXT, to_radio INTEGER DEFAULT 0,
  sig TEXT, status INTEGER, times INTEGER DEFAULT 1, lat REAL, lon REAL)""")
for uid, maker, text in (("a", "90", "440004000200BC4F"), ("b", "A4", "0102030405060708")):
    old.execute("INSERT INTO calls(uid,start,end,src,tgt,kind,sig,times,detail) VALUES(?,100,103,0,0,'signal','other',4,?)",
                (uid, f"Unrecognized signaling 00, maker {maker}, data {text}"))
old.commit()
old.close()

import core, radio, signaling

SAMPLE = "440004000200BC4F"  # from real radio traffic
GOOD, BAD = f"CW-TSBK 8090{SAMPLE}1234", f"CW-BADTSBK 8090{SAMPLE}1234"
FRAME = {"ring": 1, "slot": 0, "category": 2, "source_id": 48207, "target_id": 100, "event": "P25p1 Group", "access_code_kind": 2,
         "access_code": 0x293}


def count(table, where="1=1"):
    return core.q(f"SELECT COUNT(*) AS n FROM {table} WHERE {where}")[0]["n"]


class TalkPermit(unittest.TestCase):
    def setUp(self):
        self.carried = core.q("SELECT * FROM frames ORDER BY id")
        core.q("DELETE FROM frames")
        core.q("DELETE FROM calls")
        c = {**core.CHANNEL, "id": 1, "name": "Test", "frequency_mhz": 453.125}
        self.ch = radio.Channel(c, dict(core.RECEIVER), 0, False)

    def test_sample(self):
        self.assertTrue(self.ch.on_line(GOOD))
        f, = core.q("SELECT * FROM frames")
        self.assertEqual((f["sig"], f["src"], f["tgt"], f["crc"]), ("talk_permit", 48207, 0, 1))
        self.assertEqual(signaling.label(f), "Talk Permit Request (Motorola)")
        self.assertIn(SAMPLE, f["raw"])
        self.assertEqual(count("calls"), 0)

    def test_failed_crc(self):
        self.ch.on_line(BAD)
        f, = core.q("SELECT * FROM frames")
        self.assertEqual((f["sig"], f["src"], f["crc"]), ("damaged", 0, 0))
        self.assertIn(SAMPLE, f["raw"])
        self.assertEqual(count("calls"), 0)

    def test_other_makers_and_trunked_sites_are_left_alone(self):
        self.assertEqual(signaling.decode(GOOD.replace("8090", "80A4"))["sig"], "other")
        self.assertNotEqual(signaling.decode(GOOD, conventional=False)["sig"], "talk_permit")
        self.ch.on_line("CW-TSBK BB00" + "00" * 10)  # a site's network status broadcast
        self.ch.on_line(GOOD)
        self.assertEqual(count("frames", "sig='talk_permit'"), 0)

    def call(self, after, push):
        """A voice call from the same radio that began this long after now."""
        begun = time.time() + after
        self.ch.starts.setdefault(48207, []).append(begun)
        self.ch.on_event({**FRAME, "push": push, "event_start_time": int(begun), "event_time": int(begun) + 3})

    def test_linked_to_the_call_it_led_to(self):
        self.ch.on_line(GOOD)
        self.call(signaling.LINK_SECONDS - 0.2, 1)
        self.assertEqual(core.q("SELECT call_id FROM frames")[0]["call_id"], core.q("SELECT id FROM calls")[0]["id"])

    def test_not_linked_to_a_later_call(self):
        self.ch.on_line(GOOD)
        self.call(signaling.LINK_SECONDS + 0.3, 2)
        self.assertIsNone(core.q("SELECT call_id FROM frames")[0]["call_id"])

    def test_0_old_entries_are_relabeled(self):
        a, b = self.carried
        self.assertEqual((a["sig"], a["src"], a["raw"], a["times"]), ("talk_permit", 48207, SAMPLE, 4))
        self.assertEqual((b["sig"], b["raw"]), ("other", "0102030405060708"))


class Signaling(unittest.TestCase):
    def test_emergency_alarm(self):
        m = signaling.decode("CW-TSBK A7000000000001000FA1FD7D")
        self.assertEqual((m["sig"], m["src"], m["tgt"]), ("emergency", 4001, 1))

    def test_affiliation(self):
        m = signaling.decode("CW-TSBK A800000123006400BC4F0000")
        self.assertEqual((m["sig"], m["src"], m["tgt"]), ("affiliation", 48207, 100))

    def test_mdc(self):
        self.assertEqual(signaling.describe_mdc({"op": 1, "arg": 128, "unit": 0x1234})["sig"], "ptt")
        self.assertEqual(signaling.describe_mdc({"op": 0, "arg": 128, "unit": 0x1234})["sig"], "emergency")


class Dvrs(unittest.TestCase):
    """Captured from XTL and XTS radios on a conventional repeater."""

    def test_registration_with_its_crc(self):
        raw = "A89000000000" + "0100BC50" + "F3E0"
        crc = 0
        for bit in (b >> k & 1 for b in bytes.fromhex(raw)[:10] for k in range(7, -1, -1)):
            crc = (crc << 1 & 0xFFFF) ^ (0x1021 if crc >> 15 ^ bit else 0)
        self.assertEqual(crc ^ 0xFFFF, 0xF3E0)
        m = signaling.decode("CW-TSBK " + raw)
        self.assertEqual((m["sig"], m["src"], m["tgt"]), ("dvrs_register", 48208, 0))
        self.assertNotEqual(signaling.decode("CW-TSBK " + raw, conventional=False)["sig"], "dvrs_register")

    def test_grant(self):
        for raw, who in (("0F90100000F000BC50", 48208), ("0F90100000D000BC4F", 48207)):
            m = signaling.decode("CW-LC " + raw)
            self.assertEqual((m["sig"], m["src"], m["raw"]), ("dvrs_grant", who, raw))
        self.assertNotIn("dvrs_grant", signaling.CALL_LOG)

    def test_the_standard_end_of_call_is_not_one(self):
        self.assertEqual(signaling.decode("CW-LC 0F0000000000000000")["title"], "Call ended")

    def test_older_rows_are_relabeled(self):
        self.addCleanup(core.q, "DELETE FROM frames WHERE chan=77")
        for kind, raw in (("TSBK", "A890000000000100BC50F3E0"), ("LC", "0F90100000F000BC50"), ("LC", "0F9010")):
            core.q("INSERT INTO frames(at,last,chan,kind,sig,title,raw) VALUES(1,1,77,?,'other','Unrecognized',?)", kind, raw)
        core.decode_again()
        self.assertEqual([r["sig"] for r in core.q("SELECT sig FROM frames WHERE chan=77 ORDER BY id")], ["dvrs_register", "dvrs_grant", "other"])


class Repeats(unittest.TestCase):
    def test_every_repeat_is_counted_once_it_stops(self):
        self.addCleanup(core.q, "DELETE FROM frames WHERE chan=77")
        self.addCleanup(core.q, "DELETE FROM calls WHERE chan=77")
        ch = radio.Channel({**core.CHANNEL, "id": 77, "name": "Test", "frequency_mhz": 453.125}, dict(core.RECEIVER), 0, False)
        for _ in range(3):
            ch.on_line("CW-CSBK 1 9F1000000007D20007D1")
        ch.settle(time.time() + 2)
        self.assertEqual([r["times"] for r in core.q("SELECT times FROM frames WHERE chan=77")], [3])


class Dmr(unittest.TestCase):
    def test_private_alert_and_its_answer(self):
        a = signaling.decode("CW-CSBK 1 9F1000000007D20007D1")
        self.assertEqual((a["sig"], a["src"], a["tgt"], a["to_radio"], a["slot"]), ("page", 2001, 2002, True, 1))
        b = signaling.decode("CW-CSBK 2 A01000000007D10007D2")
        self.assertEqual((b["sig"], b["src"], b["tgt"]), ("ack", 2002, 2001))

    def test_radio_check_names_who_asked(self):
        a, b = signaling.decode("CW-CSBK 1 A41000000007D10007D2"), signaling.decode("CW-CSBK 1 A41000800007D10007D2")
        self.assertEqual((a["title"], a["src"], a["tgt"]), ("Radio check", 2001, 2002))
        self.assertEqual((b["title"], b["src"], b["tgt"]), ("Radio check answered", 2002, 2001))

    def test_remote_commands_captured_from_113_to_197(self):
        for raw, sig, title in (("9D1000010000710000C5", "monitor", "Remote monitor"), ("A410007E0000710000C5", "enable", "Radio enable"),
                                ("A410007F0000710000C5", "disable", "Radio disable")):
            m = signaling.decode("CW-CSBK 1 " + raw)
            self.assertEqual((m["sig"], m["title"], m["src"], m["tgt"], m["to_radio"]), (sig, title, 113, 197, True))
            self.assertIn(sig, signaling.CALL_LOG)

    def test_emergency(self):
        a = signaling.decode("CW-CSBK 1 A71000000000640007D1")
        self.assertEqual((a["sig"], a["src"], a["tgt"]), ("emergency", 2001, 100))

    def test_repeater_chatter_is_not_a_call(self):
        for raw in ("BE10C300000000000000", "BD10800200FFFF03082C", "81060405070C0D000002"):
            self.assertNotIn(signaling.decode("CW-CSBK 1 " + raw)["sig"], signaling.CALL_LOG)


class Planning(unittest.TestCase):
    def plan(self, *mhz):
        p = radio.plan([{"id": i, "frequency_mhz": f, "priority": False} for i, f in enumerate(mhz)])
        for s in p["stops"]:
            for c in s["channels"]:
                off = abs(c["frequency_mhz"] * 1e6 - s["center"])
                self.assertTrue(radio.CENTER_GAP <= off <= p["rate"] * radio.EDGE, (mhz, off))
        return [len(s["channels"]) for s in p["stops"]]

    def test_close_channels_share_one_tuning(self):
        self.assertEqual(self.plan(453.125, 453.8125, 454.9), [3])
        self.assertEqual(self.plan(453.125), [1])

    def test_far_channels_hop(self):
        self.assertEqual(self.plan(453.125, 453.8, 460.0125, 462.55), [2, 1, 1])


if __name__ == "__main__":
    unittest.main()
