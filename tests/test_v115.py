"""Channels that are digital and analog, Quick Call II over P25 voice, which tones a destination gets, and the alert with what was said."""
import array, math, os, random, socket, sys, tempfile, time, unittest

os.environ["CONVWATCH_DATA"] = tempfile.mkdtemp()
for name in [os.path.splitext(f)[0] for f in os.listdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) if f.endswith(".py")]:
    sys.modules.pop(name, None)  # another test file may have loaded these with its own empty folder
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server
core, alerts, radio, transcribe, pager = server.core, server.alerts, server.radio, server.transcribe, server.radio.pager


def place(pid, **more):
    return {"id": pid, "kind": "ntfy", "name": pid, "on": True, "events": ["tone"], "chans": None, "short": False, "days": None, "from": None, "to": None,
            "server": "https://ntfy.sh", "topic": "convwatch-test-topic", "token": "", **more}


def coded(hz, seconds, shift=0.0, rng=random.Random(7)):
    """A tone the way P25 voice brings it: a little off, and wandering."""
    out, phase, f = array.array("h"), 0.0, hz
    for n in range(int(seconds * 8000)):
        if n % 160 == 0:
            f = hz * (1 + shift + rng.gauss(0, .015))
        phase += 2 * math.pi * f / 8000
        out.append(int(5000 * math.sin(phase) + rng.gauss(0, 60)))
    return out


def talk(seconds):
    out, phase = array.array("h"), 0.0
    for n in range(int(seconds * 8000)):
        phase += 2 * math.pi * (130 + 40 * math.sin(n / 900)) / 8000
        out.append(int(sum(3000 / k * math.sin(k * phase) for k in (1, 2, 3, 5, 7))))
    return out


class Modes(unittest.TestCase):
    def test_what_each_type_hears(self):
        got = {m: [k for k in ("p25", "dmr", "analog") if core.hears({"mode": m}, k)] for m in core.MODES}
        self.assertEqual(got, {"p25": ["p25"], "dmr": ["dmr"], "both": ["p25", "dmr"], "p25a": ["p25", "analog"], "dmra": ["dmr", "analog"], "analog": ["analog"], "am": []})
        with self.assertRaises(core.Bad):
            core.clean_channel({"frequency_mhz": 453.1, "mode": "p25+analog"})

    def mixed(self, mode, slot=50):
        c = {**core.clean_channel({"frequency_mhz": 453.1, "mode": mode, "nac": "293", "color_code": "4", "tone": "100.0"}), "id": 7}
        m = radio.Mixed(c, {**core.RECEIVER, "id": 1}, slot, True, iter(range(slot + 1, slot + 9)))
        self.addCleanup(lambda: [s.close() for s in m.splitter.doors])
        return m

    def test_two_decoders_that_share_nothing_but_the_channel(self):
        m = self.mixed("p25a")
        a, b = m.argv(), m.side.argv()
        self.assertIn("-f1", a), self.assertIn("--nac-allow", a), self.assertNotIn("--squelch", a)
        self.assertIn("-fA", b), self.assertIn("--tone-allow", b), self.assertNotIn("--nac-allow", b)
        self.assertEqual((m.id, m.side.id, m.dir), (7, 7, m.side.dir))
        for x in ("journal", "mark", "token", "api_port", "audio_port", "iq_port"):
            self.assertNotEqual(getattr(m, x), getattr(m.side, x), x)
        self.assertEqual(len({m.tuner_port, m.iq_port, m.side.iq_port}), 3)
        self.assertIn("--dcc-allow", self.mixed("dmra", 60).argv())

    def test_calls_and_troubles_of_both_halves_are_the_channels(self):
        m = self.mixed("p25a", 70)
        m.set(decoder="running", message="")
        m.side.calls = [{"kind": "analog"}]
        m.side.on_air(time.time())
        self.assertEqual(radio.status[7]["calls"], [{"kind": "analog"}])
        m.side.set(decoder="error", message="Broken")
        self.assertEqual((radio.status[7]["decoder"], radio.status[7]["message"]), ("error", "Broken"))
        m.side.set(decoder="running", message="")
        self.assertEqual((radio.status[7]["decoder"], radio.status[7]["message"]), ("running", ""))

    def test_only_frames_that_passed_count_as_digital(self):
        for line, good in (("00:00:05 Sync: +P25p1 NAC/CC: 293;  LDU2", 1), ("Sync: -DMR  [slot1]  slot2  | Color Code=01 | CSBK", 1), ("Sync: no sync", 0),
                           ("Sync: -P25p1   [acquisition sync, 1 sign errors, dropped: NID failed]", 0), ("Sync: +DMR   slot1  [slot2] | Color Code=XX | VC1*", 0)):
            self.assertEqual(bool(radio.DIGITAL.search(line)), bool(good), line)

    def test_the_analog_half_gets_quiet_where_it_was_digital(self):
        digital, n = [], radio.Splitter.PIECE
        s = radio.Splitter(1, [0, 0], digital)
        self.addCleanup(lambda: [d.close() for d in s.doors])
        got = []
        s.give = lambda which, data: got.append(data[:1])
        piece = lambda v: array.array("h", [v] * (n // 2)).tobytes()
        quiet, loud = piece(3), piece(9000)
        s.waiting.extend([(100.0, quiet), (101.0, loud), (102.0, loud), (110.0, loud)])
        digital[:] = [102.2]
        s.release(105)
        self.assertEqual(got, [quiet[:1], loud[:1], quiet[:1]])  # the last piece is still too fresh to tell


class Pager(unittest.TestCase):
    def hear(self, *parts):
        out, ear = [], pager.Ear(lambda a, b: out.append((a, b)))
        for p in parts:
            for i in range(0, len(p), 160):
                ear.feed(p[i:i + 160])
        ear.quiet()
        return out

    def test_a_page_through_the_voice_coder(self):
        (a, b), = self.hear(coded(349, 1), coded(433.7, 3, .01), talk(2))
        self.assertLess(pager.off((a, b), (349, 433.7)), .025)
        self.assertEqual(len(self.hear(coded(707.3, 1, -.04), coded(953.7, 3, .02))), 1)

    def test_a_long_tone_and_what_is_no_page(self):
        (a, b), = self.hear(coded(1000, 6))
        self.assertAlmostEqual(a / 1000, 1, 1)
        self.assertEqual(b, 0)
        self.assertEqual(self.hear(talk(10)), [])
        self.assertEqual(self.hear(coded(900, .3), talk(1), coded(1200, .4)), [])
        self.assertEqual(self.hear(array.array("h", bytes(32000))), [])

    def test_a_known_pair_goes_before_the_nearest_reed(self):
        reeds = alerts.REEDS
        self.assertEqual(pager.name((343, 434), [], [], reeds), (339.6, 433.7))
        self.assertEqual(pager.name((343, 434), [(349.0, 433.7), (600.9, 433.7)], [(339.6, 433.7)], reeds), (349.0, 433.7))
        self.assertEqual(pager.name((343, 434), [], [(349.0, 433.7)], reeds), (349.0, 433.7))
        self.assertEqual(pager.name((343, 0), [(343.0, 433.7)], [], reeds), (339.6, 0))


class Base(unittest.TestCase):
    def setUp(self):
        for t in ("calls", "texts", "names2", "frames"):
            core.q(f"DELETE FROM {t}")
        core.settings.update(watch={}, channels=[{**core.CHANNEL, "id": 1, "name": "Fire", "mode": "p25", "frequency_mhz": 453.1}])
        alerts.places[:] = []
        for d in (alerts.pairs, alerts.told, alerts.paged):
            d.clear()
        self.sent()

    def sent(self):
        out = []
        while not alerts.outbox.empty():
            out.append(alerts.outbox.get())
        return out

    def who(self, m):
        return [p["id"] for p in alerts.places if alerts.wants(p, m[0], m[3], m[5])]

    def told(self, tone):
        alerts.told.clear(), alerts.paged.clear()
        alerts.toned(1, tone, 1000)
        return self.who(self.sent()[0])


class Picks(Base):
    def test_all_named_or_only_some(self):
        one = alerts.save_tone({"a": 349, "b": 433.7, "name": "Station 1"})
        alerts.save_tone({"a": 707.3, "b": 953.7, "name": "Station 2"})
        alerts.places[:] = [place("all"), place("named", named_tones=True), place("one", tones=[one]), place("off", events=["quiet"], tones=[one])]
        self.assertEqual(self.told("349.0/433.7"), ["all", "named", "one"])
        self.assertEqual(self.told("707.3/953.7"), ["all", "named"])
        self.assertEqual(self.told("600.9/746.8"), ["all"])

    def test_saving_picks_and_pairs_with_their_own_destinations_agree(self):
        alerts.places[:] = [place("a"), place("b")]
        one = alerts.save_tone({"a": 349, "b": 433.7, "name": "Station 1", "to": ["a"]})
        two = alerts.save_tone({"a": 707.3, "b": 953.7, "name": "Station 2"})
        alerts.save_place({**alerts.find("b"), "tones": [one]})
        self.assertEqual((self.told("349.0/433.7"), self.told("707.3/953.7")), (["a", "b"], ["a"]))
        alerts.save_place({**alerts.find("a"), "tones": [two]})
        self.assertEqual((self.told("349.0/433.7"), self.told("707.3/953.7")), (["b"], ["a"]))
        with self.assertRaises(core.Bad):
            alerts.save_place({**alerts.find("a"), "tones": []})
        alerts.save_place({**alerts.find("a"), "events": ["quiet"], "tones": None})
        self.assertEqual(alerts.find("a")["tones"], [two])  # turned off, not forgotten

    def test_picks_follow_a_pair_that_is_corrected(self):
        core.q("INSERT INTO calls(uid,start,end,chan,kind,proto,sig,tone,detail) VALUES('t',5,6,1,'signal','P25','tones','339.6/433.7','Quick Call II, 339.6 then 433.7 Hz')")
        rough, = alerts.tone_list()
        self.assertTrue(rough["rough"])
        alerts.places[:] = [place("a", tones=[rough["key"]])]
        key = alerts.save_tone({"key": rough["key"], "a": 349, "b": 433.7, "name": "Station 1"})
        self.assertEqual(alerts.find("a")["tones"], [key])
        self.assertEqual([(t["key"], t["heard"]) for t in alerts.tone_list()], [(key, 1)])
        self.assertEqual(core.q("SELECT detail FROM calls")[0]["detail"], "Quick Call II, 349.0 then 433.7 Hz")
        self.assertEqual(alerts.nearest(343, 436), (349.0, 433.7))


class Words(Base):
    def call(self, uid, start, end, text=None, wav="n.wav"):
        core.q("INSERT INTO calls(uid,start,end,chan,src,tgt,kind,wav,ms) VALUES(?,?,?,1,4001,100,'group',?,3000)", uid, int(start), int(end), wav)
        r = core.q("SELECT id,chan FROM calls WHERE uid=?", uid)[0]
        if text is not None:
            self.write(uid, text)
        return r

    def write(self, uid, text):
        core.q("INSERT OR REPLACE INTO texts(call_id,at,text,words) VALUES((SELECT id FROM calls WHERE uid=?),1,?,'[]')", uid, text)
        alerts.check_call(uid)

    def test_the_next_transmission_within_five_seconds(self):
        now = int(time.time()) - 60
        for wait, comes in ((4, True), (5, True), (7, False)):
            self.setUp()
            alerts.places[:] = [place("words", tone_words=True), place("plain"), place("short", tone_words=True, short=True)]
            self.call("page", now - 5, now)
            alerts.toned(1, "349.0/433.7", now + .4)
            self.assertEqual(self.who(self.sent()[0]), ["words", "plain", "short"])
            self.call("next", now + wait, now + wait + 6, "Engine two, structure fire")
            got = self.sent()
            self.assertEqual(len(got), int(comes), wait)
            if comes:
                self.assertEqual((got[0][1], got[0][2], self.who(got[0])), ("After the 349.0 then 433.7 Hz tones", "Engine two, structure fire", ["words"]))

    def test_voice_in_the_same_transmission(self):
        now = int(time.time()) - 60
        self.call("page", now - 5, now + 8)
        alerts.toned(1, "349.0/433.7", now)
        self.sent()
        self.write("page", "")  # nothing was said in it after all
        self.assertEqual(self.sent(), [])
        self.call("next", now + 5, now + 9, "Copy")
        self.assertEqual([m[2] for m in self.sent()], ["Copy"])

    def test_stations_paged_in_a_row_share_the_words(self):
        now = int(time.time()) - 60
        one = alerts.save_tone({"a": 349, "b": 433.7, "name": "Station 1"})
        alerts.save_tone({"a": 707.3, "b": 953.7, "name": "Station 2"})
        alerts.places[:] = [place("first", tones=[one], tone_words=True)]
        alerts.toned(1, "349.0/433.7", now)
        alerts.toned(1, "707.3/953.7", now + 5)
        self.assertEqual([m[1] for m in self.sent()], ["Tone-out: Station 1", "Tone-out: Station 2"])
        self.call("next", now + 7, now + 12, "Both stations respond")
        got, = self.sent()
        self.assertEqual((got[1], self.who(got)), ("After the Station 1 and Station 2 tones", ["first"]))

    def test_only_that_call_is_written_down_when_transcripts_are_off(self):
        now = int(time.time()) - 3
        self.call("other", now - 40, now - 30)
        self.call("page", now - 5, now)
        alerts.toned(1, "349.0/433.7", now)
        self.call("next", now + 2, now + 6)
        transcribe.recorded("next")
        self.assertEqual(core.q("SELECT * FROM texts"), [])  # nobody asked for the words
        alerts.places[:] = [place("words", tone_words=True)]
        for uid in ("other", "page", "next"):
            transcribe.recorded(uid)
        self.assertEqual([r["uid"] for r in core.q("SELECT uid FROM calls WHERE id IN (SELECT call_id FROM texts)")], ["next"])


if __name__ == "__main__":
    unittest.main()
