"""AM for aircraft, and the fixed squelch level."""
import os, sys, tempfile, unittest

os.environ["CONVWATCH_DATA"] = tempfile.mkdtemp()
for name in [os.path.splitext(f)[0] for f in os.listdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) if f.endswith(".py")]:
    sys.modules.pop(name, None)  # another test file may have loaded these with its own empty folder
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server
core, radio = server.core, server.radio


class Aircraft(unittest.TestCase):
    def argv(self, **more):
        c = {**core.clean_channel({"frequency_mhz": 119.1, "mode": "am", **more}), "id": 7}
        return radio.Channel(c, {**core.RECEIVER, "id": 1, "auto_ppm": True}, 80, False).argv()

    def after(self, a, flag):
        return a[a.index(flag) + 1]

    def test_channel_names_become_frequencies(self):
        for typed, real in ((118, 118), (118.005, 118), (118.01, 118.008333), (118.015, 118.016667), (118.02, 118.025), (118.03, 118.025), (120.07, 120.075),
                            (121.5, 121.5), (119.175, 119.175), (118.008333, 118.008333), (257.82, 257.825), (27.185, 27.185)):
            c = core.clean_channel({"frequency_mhz": typed, "mode": "am"})
            self.assertAlmostEqual(c["frequency_mhz"], real, places=6, msg=typed)
            self.assertEqual(core.clean_channel(c)["frequency_mhz"], c["frequency_mhz"], "saving it again must not move it")
        self.assertEqual(core.clean_channel({"frequency_mhz": 118.01, "mode": "analog"})["frequency_mhz"], 118.01)

    def test_decoder_options(self):
        core.keys["0001"] = {"label": "", "type": "aes256", "key": "00"}
        self.addCleanup(core.keys.clear)
        a = self.argv(tone="100.0", squelch="noise")  # what an FM channel had before its type was changed
        self.assertIn("-fM", a), self.assertEqual(self.after(a, "--squelch"), "auto"), self.assertEqual(self.after(a, "--am-bandwidth-hz"), "10000")
        for x in ("--tone-allow", "--nfm-bandwidth-hz", "-K", "--auto-ppm", "-fA"):
            self.assertNotIn(x, a)
        self.assertEqual(self.after(self.argv(squelch_margin=15, analog_width="narrow"), "--squelch"), "auto+15")
        self.assertEqual(self.after(self.argv(analog_width="narrow"), "--am-bandwidth-hz"), "6000")

    def test_fixed_level(self):
        for mode in ("am", "analog"):
            self.assertEqual(self.after(self.argv(mode=mode, squelch="level", squelch_level="-55", squelch_margin=12), "--squelch"), "-55")
        for bad in (-101, 0, 10):
            with self.assertRaises(core.Bad):
                core.clean_channel({"frequency_mhz": 119.1, "mode": "am", "squelch": "level", "squelch_level": bad})

    def test_am_is_not_searched_for_pages_or_radio_ids(self):
        self.assertFalse(any(core.hears({"mode": "am"}, k) for k in ("p25", "dmr", "analog")))

    def test_an_mmdvm_board_cannot_do_it(self):
        c = {**core.clean_channel({"frequency_mhz": 119.1, "mode": "am"}), "id": 1}
        with self.assertRaises(core.Bad):
            radio.check([c], [{**core.RECEIVER, "source": "mmdvm", "modem_port": "/dev/ttyACM0"}], True)


if __name__ == "__main__":
    unittest.main()
