"""AM for aircraft, the fixed squelch level, and Morse code."""
import array, math, os, random, sys, tempfile, unittest, wave

os.environ["CONVWATCH_DATA"] = tempfile.mkdtemp()
for name in [os.path.splitext(f)[0] for f in os.listdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) if f.endswith(".py")]:
    sys.modules.pop(name, None)  # another test file may have loaded these with its own empty folder
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server
core, radio, transcribe = server.core, server.radio, server.transcribe
morse = transcribe.morse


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



class Ports(unittest.TestCase):
    """Two programs on one port stop a receiver, so every channel needs its own, whatever was running before."""

    def check(self, *chans):
        core.settings["channels"] = [{**core.clean_channel({"frequency_mhz": f, "mode": m, "receiver": r}), "id": i} for i, f, m, r in chans]
        radio.apply()
        ports = [p for c in radio.running.values() for x in (c, c.side) if x for p in {x.iq_port, x.tuner_port, x.api_port, x.audio_port, x.audio_port + 2}]
        self.assertEqual(len(radio.running), len(chans))
        self.assertEqual(len(ports), len(set(ports)), sorted(ports))

    def test_no_two_channels_share_a_port(self):
        old = {k: core.settings[k] for k in ("channels", "receivers")}
        quiet = lambda *a: None
        saved = [(c, n, c.__dict__[n]) for c, names in ((radio.Channel, ("begin", "finish")), (radio.Mixed, ("begin",)), (radio.Tuner, ("begin",))) for n in names]

        def finish():
            for c, n, v in saved:
                setattr(c, n, v)
            core.settings.update(old)
            for d in (radio.running, radio.scanners, radio.marks, radio.tuners, radio.status):
                d.clear()
        self.addCleanup(finish)
        for c, n, _ in saved:
            setattr(c, n, quiet)
        close = lambda m: [s.close() for s in m.splitter.doors]
        radio.Mixed.finish, before = close, radio.Mixed.finish
        self.addCleanup(setattr, radio.Mixed, "finish", before)
        radio.Tuner.finish, real = lambda t: None, radio.Tuner.finish
        self.addCleanup(setattr, radio.Tuner, "finish", real)
        core.settings["receivers"] = [{**core.RECEIVER, "id": 1}, {**core.RECEIVER, "id": 2, "device": "1"}]
        mixed = (1, 453.1, "p25a", 1)
        self.check(mixed)
        self.check(mixed, (2, 119.1, "am", 2), (3, 119.5, "am", 2))  # a second dongle, while the first keeps running
        self.check(mixed, (2, 453.3, "am", 1), (4, 453.5, "dmra", 1), (5, 453.7, "p25", 1))
        self.check((2, 453.3, "am", 1), (4, 453.5, "dmra", 1), mixed)
        self.check()


def send(text, wpm=20, hz=800, noise=100, level=6000):
    """Morse code at 8 kHz, with half a second of near silence around it."""
    signs, dot, keys = {v: k for k, v in morse.CODE.items()}, 1.2 / wpm, [(0, .5)]
    for word in text.split():
        for ch in word:
            for s in signs[ch]:
                keys += [(1, dot * (3 if s == "-" else 1)), (0, dot)]
            keys.append((0, 2 * dot))
        keys.append((0, 4 * dot))
    rng, out = random.Random(4), array.array("h")
    for on, seconds in keys + [(0, .5)]:
        for _ in range(int(seconds * 8000)):
            out.append(int(on * level * math.sin(2 * math.pi * hz * len(out) / 8000) + rng.gauss(0, noise)))
    return out


def talk(seconds):
    out, phase = array.array("h"), 0.0
    for n in range(int(seconds * 8000)):
        phase += 2 * math.pi * (130 + 40 * math.sin(n / 900)) / 8000
        out.append(int((.6 + .4 * math.sin(n / 1100)) * sum(3000 / k * math.sin(k * phase) for k in (1, 2, 3, 5, 7))))
    return out


class Morse(unittest.TestCase):
    def said(self, sound):
        return [m[0] for m in morse.find(sound)]

    def test_speeds_and_pitches(self):
        for text, wpm, hz in (("DE W5ABC", 5, 600), ("KB5XYZ/R", 13, 1020), ("WPXY701", 20, 800), ("W5ABC 146.94", 30, 1200), ("WQAB123", 40, 500)):
            self.assertEqual(self.said(send(text, wpm, hz)), [text])

    def test_through_noise_and_next_to_speech(self):
        self.assertEqual(self.said(send("WPXY701", noise=750)), ["WPXY701"])
        self.assertEqual(self.said(talk(2) + send("WPXY701") + talk(2)), ["WPXY701"])

    def test_what_is_not_morse(self):
        tone = lambda hz, on, off: array.array("h", (int(6000 * math.sin(2 * math.pi * hz * n / 8000)) if n / 8000 % (on + off) < on else 0 for n in range(32000)))
        for name, sound in (("speech", talk(20)), ("a steady tone", tone(1000, 9, 0)), ("busy tone", tone(480, .5, .5)), ("beeps", tone(1000, .1, .1)), ("a courtesy K", send("K")),
                            ("a page", array.array("h", (int(6000 * math.sin(2 * math.pi * (707.3 if n < 8000 else 953.7) * n / 8000)) for n in range(32000)))), ("nothing", array.array("h"))):
            self.assertEqual(self.said(sound), [], name)

    def test_the_speech_model_never_gets_the_beeps(self):
        only = send("WPXY701").tobytes()
        rest, text = transcribe.without_morse(only)
        self.assertEqual((text, len(rest)), ("WPXY701", len(only)))
        self.assertFalse(transcribe.has_voice(transcribe.without_tones(rest)))
        before, listen = talk(2), transcribe.listen
        self.addCleanup(setattr, transcribe, "listen", listen)
        got = []
        transcribe.listen = lambda program, model, pcm, prompt: got.append(pcm) or [["Copy", 100, .9]]
        words, heard = transcribe.make("", "", transcribe.without_morse((send("WPXY701") + before).tobytes())[0], "")
        self.assertTrue(heard)
        self.assertLess(len(got[0]), len(only) // 2 + len(before) * 2, "the silence in front is left out")
        self.assertGreater(words[0][1], 3000, "times still count from the start of the recording")
        self.assertEqual(transcribe.make("", "", rest, "")[0], [])

    def test_recordings_are_searched_and_made_up_words_removed(self):
        def record(i, sound, words, kind="analog"):
            with wave.open(os.path.join(core.REC, f"{i}.wav"), "wb") as f:
                f.setnchannels(1), f.setsampwidth(2), f.setframerate(8000), f.writeframes(sound.tobytes())
            core.q("INSERT INTO calls(id,uid,start,end,src,tgt,kind,proto,chan,wav,ms) VALUES(?,?,1,2,0,0,?,'Analog',1,?,5000)", i, f"m{i}", kind, f"{i}.wav")
            core.q("INSERT INTO texts(call_id,at,text,words) VALUES(?,1,?,'[]')", i, words)
        record(901, send("WPXY701"), "WPXY701, Pat and Sam, Sam and Pat"), record(902, talk(3), "Copy"), record(903, send("WPXY701") + talk(3), "Copy"), record(904, talk(1), "Copy", "group")

        class Over(Exception):
            pass

        def stop(*a):
            raise Over
        real = transcribe.keyed
        self.addCleanup(setattr, transcribe, "keyed", real)
        transcribe.keyed = type("E", (), {"clear": lambda s: None, "wait": stop})()
        with self.assertRaises(Over):
            transcribe.look_for_morse()
        rows = {r["id"]: (r["morse"], r["text"]) for r in core.q("SELECT id,morse,(SELECT text FROM texts WHERE call_id=calls.id) AS text FROM calls WHERE id>900")}
        self.assertEqual(rows, {901: ("WPXY701", ""), 902: ("", "Copy"), 903: ("WPXY701", "Copy"), 904: (None, "Copy")})
        admin = {"admin": True, "perms": [], "channels": None, "tgs": None}
        for f, want in (({"type": ["morse"]}, {901, 903}), ({"say": ["wpxy"]}, {901, 903}), ({"say": ["copy"]}, {902, 903, 904})):
            w, args = server.call_filter(f, admin)
            self.assertEqual({r["id"] for r in core.q(f"SELECT id FROM calls WHERE id>900 AND {w}", *args)}, want, f)


if __name__ == "__main__":
    unittest.main()
