import array, math, os, random, shutil, socket, subprocess, sys, tempfile, threading, time, unittest, wave, io

os.environ.setdefault("CONVWATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import core, alerts, mqtt, recaps, reports, transcribe


def tone(hz, seconds, amp=8000, noise=0):
    return array.array("h", (int(amp * math.sin(2 * math.pi * hz * n / 8000) + random.gauss(0, noise)) for n in range(int(seconds * 8000))))


def voice(seconds):
    """Something with a moving pitch and several harmonics, as speech has."""
    out, phase = array.array("h"), 0.0
    for n in range(int(seconds * 8000)):
        phase += 2 * math.pi * (130 + 40 * math.sin(n / 900)) / 8000
        out.append(int(sum(3000 / k * math.sin(k * phase) for k in (1, 2, 3, 5, 7)) + random.gauss(0, 100)))
    return out


def sent():
    out = []
    while not alerts.outbox.empty():
        out.append(alerts.outbox.get())
    return out


def reset():
    for t in ("calls", "texts", "frames", "names", "names2"):
        core.q(f"DELETE FROM {t}")
    core.settings.update(watch={}, channels=[{**core.CHANNEL, "id": 1, "name": "Fire", "mode": "analog", "frequency_mhz": 453.1}])
    for d in (alerts.told, alerts.paged, alerts.armed, alerts.silent):
        d.clear()
    sent()


def call(uid, start, text=None, ms=3000, src=4001, errs=None, chan=1, tgt=100):
    core.q("INSERT INTO calls(uid,start,end,chan,src,tgt,kind,wav,ms,errs) VALUES(?,?,?,?,?,?,'group','n.wav',?,?)", uid, int(start), int(start) + 3, chan, src, tgt, ms, errs)
    if text:
        core.q("INSERT INTO texts(call_id,at,text,words) VALUES((SELECT id FROM calls WHERE uid=?),?,?,'[]')", uid, int(start), text)


class Tones(unittest.TestCase):
    def test_paging_tones_are_silenced_and_timing_kept(self):
        audio = voice(1) + tone(707.3, 1, noise=200) + tone(953.7, 3, noise=200) + voice(1)
        out = transcribe.without_tones(audio.tobytes())
        x = array.array("h", out)
        self.assertEqual(len(x), len(audio))
        self.assertEqual(max(map(abs, x[8400:39600])), 0)
        self.assertEqual(x[:7000], audio[:7000])
        self.assertEqual(x[-7000:], audio[-7000:])

    def test_a_page_with_nothing_said_has_no_speech(self):
        self.assertFalse(transcribe.has_voice(transcribe.without_tones((tone(1000, 2) + tone(1400, 2)).tobytes())))

    def test_speech_and_short_beeps_stay(self):
        audio = (voice(3) + tone(910, .2)).tobytes()
        self.assertEqual(transcribe.without_tones(audio), audio)

    @unittest.skipUnless(shutil.which("espeak-ng"), "needs espeak-ng")
    def test_spoken_words_are_untouched(self):
        for how in (["-s", "150"], ["-s", "90", "-p", "20"], ["-s", "120", "-v", "en+f3"]):
            raw = subprocess.run(["espeak-ng", *how, "--stdout", "Engine one to dispatch, we are on scene at the grain elevator. Nooooo smoooke showing, ooooone moment."], capture_output=True, check=True).stdout
            with wave.open(io.BytesIO(raw)) as f:
                rate, x = f.getframerate(), array.array("h", f.readframes(10 ** 7))
            low = array.array("h", (x[int(i * rate / 8000)] for i in range(int(len(x) * 8000 / rate))))
            out = array.array("h", transcribe.without_tones(low.tobytes()))
            self.assertLess(sum(a != b for a, b in zip(out, low)) / len(low), .02, how)


def heard(samples):
    return transcribe.has_voice(transcribe.without_tones(samples.tobytes()))


class Voice(unittest.TestCase):
    def test_nothing_said(self):
        random.seed(7)
        hiss = lambda s, amp: array.array("h", (max(-32768, min(32767, int(random.gauss(0, amp)))) for _ in range(int(s * 8000))))
        rumble, v = array.array("h"), 0.0
        for n in hiss(2, 3000):
            v = .9 * v + .1 * n
            rumble.append(int(v * 3))
        click = array.array("h", bytes(3200)) + array.array("h", [20000, -18000, 9000, -4000]) + array.array("h", bytes(3200))
        for name, audio in (("silence", array.array("h", bytes(32000))), ("faint hum", tone(150, 2, 60)), ("hiss", hiss(3, 200)), ("squelch crash", hiss(.2, 9000)),
                            ("long loud noise", hiss(8, 6000)), ("rumble", rumble), ("click", click), ("beep", tone(910, .2)), ("low beep", tone(300, .25))):
            self.assertFalse(heard(audio), name)

    def test_a_quarter_second_of_voice_is_enough(self):
        self.assertTrue(heard(voice(.25)))
        self.assertTrue(heard(array.array("h", bytes(32000)) + voice(.25)))

    @unittest.skipUnless(shutil.which("espeak-ng"), "needs espeak-ng")
    def test_quick_answers_count_even_when_quiet(self):
        for word in ("copy", "roger", "okay", "ten four", "yes", "no", "clear", "go"):
            for how in (["-s", "200"], ["-s", "170", "-v", "en+f3"]):
                raw = subprocess.run(["espeak-ng", *how, "--stdout", word], capture_output=True, check=True).stdout
                with wave.open(io.BytesIO(raw)) as f:
                    rate, x = f.getframerate(), array.array("h", f.readframes(10 ** 7))
                for level in (1, .1):
                    low = array.array("h", (int(x[int(i * rate / 8000)] * level) for i in range(int(len(x) * 8000 / rate))))
                    self.assertTrue(heard(low), (word, how, level))

    def test_guesses_are_dropped(self):
        self.assertEqual(transcribe.confident([["um", 0, .2], ["the", 90, .3]]), [])
        self.assertEqual(transcribe.confident([]), [])
        self.assertTrue(transcribe.confident([["Copy.", 0, .62]]))


class Alerting(unittest.TestCase):
    def setUp(self):
        reset()

    def place(self, **kw):
        return {"on": True, "events": list(alerts.EVENTS), "chans": None, "short": False, "days": None, "from": None, "to": None, **kw}

    def test_hours_and_days(self):
        at = lambda d, h: time.mktime((2027, 3, d, h, 30, 0, 0, 0, -1))  # March 1, 2027 is a Monday
        day = self.place(**{"from": 8, "to": 17, "days": [0, 1, 2, 3, 4]})
        self.assertTrue(alerts.on_time(day, at(1, 8)))
        self.assertFalse(alerts.on_time(day, at(1, 17)))
        self.assertFalse(alerts.on_time(day, at(6, 9)))  # Saturday
        night = self.place(**{"from": 18, "to": 7, "days": [4]})  # Friday night into Saturday
        self.assertTrue(alerts.on_time(night, at(5, 23)))
        self.assertTrue(alerts.on_time(night, at(6, 3)))
        self.assertFalse(alerts.on_time(night, at(5, 3)))
        self.assertFalse(alerts.on_time(night, at(5, 12)))

    def test_emergencies_ignore_the_schedule(self):
        never = self.place(days=[])
        self.assertTrue(alerts.wants(never, "emergency", 1, {}))
        self.assertFalse(alerts.wants(never, "tone", 1, {}))

    def test_saving_a_schedule(self):
        alerts.places.clear()
        b = {"kind": "webhook", "url": "http://127.0.0.1:1/", "events": ["tone"], "from": "22", "to": "6", "days": [0, 1, 2, 3, 4, 5, 6]}
        alerts.save_place(b)
        self.assertEqual((alerts.places[0]["from"], alerts.places[0]["to"], alerts.places[0]["days"]), (22, 6, None))
        for bad in ({"to": ""}, {"days": []}, {"from": "24"}):
            with self.assertRaises(core.Bad):
                alerts.save_place({**b, **bad})
        alerts.places.clear()

    def test_tone_out_then_what_was_said(self):
        core.q("INSERT INTO names2(type,id,name) VALUES('tones',?,'Station 2')", alerts.tone_key("707.3/953.7"))
        now = time.time()
        alerts.toned(1, "707.3/953.7", now)
        alerts.toned(1, "707.3/953.7", now + 1)
        first = sent()
        self.assertEqual([m[1] for m in first], ["Tone-out: Station 2"])
        call("a", now + 2, "Station two, structure fire on Main")
        call("b", now + 4, "Engine two responding")
        core.q("UPDATE texts SET text=NULL WHERE call_id=(SELECT id FROM calls WHERE uid='a')")
        alerts.check_call("b")  # written first, but it is not the page
        self.assertEqual(sent(), [])
        core.q("UPDATE texts SET text='Station two, structure fire on Main' WHERE call_id=(SELECT id FROM calls WHERE uid='a')")
        alerts.check_call("a")
        alerts.check_call("a")
        (event, title, text, chan, plain, facts), = sent()
        self.assertEqual((title, text), ("After the Station 2 tones", "Station two, structure fire on Main"))
        self.assertFalse(alerts.wants(self.place(), event, chan, facts))  # not asked for
        self.assertFalse(alerts.wants(self.place(tone_words=True, short=True), event, chan, facts))
        self.assertTrue(alerts.wants(self.place(tone_words=True), event, chan, facts))

    def test_only_named_tones(self):
        alerts.toned(1, "600.0", time.time())
        facts = sent()[0][5]
        self.assertFalse(alerts.wants(self.place(named_tones=True), "tone", 1, facts))
        self.assertTrue(alerts.wants(self.place(), "tone", 1, facts))

    def test_silence(self):
        core.settings["watch"] = {"1": alerts.clean_watch({"quiet": "2", "tgs": {"100": {"quiet": 9}}})}
        self.assertEqual(core.settings["watch"]["1"]["tgs"], {})
        t = time.time()
        alerts.check_quiet(1, "Fire", True, t)
        alerts.check_quiet(1, "Fire", True, t + 7100)
        self.assertEqual(sent(), [])
        alerts.check_quiet(1, "Fire", True, t + 7300)
        alerts.check_quiet(1, "Fire", True, t + 9000)
        self.assertEqual([m[1] for m in sent()], ["Fire has been silent for 2 hours"])
        call("c", t + 9100)
        alerts.check_quiet(1, "Fire", True, t + 9110)
        self.assertEqual([m[1] for m in sent()], ["Fire is heard again"])
        alerts.check_quiet(1, "Fire", False, t + 30000)  # broken or paused: not silence
        alerts.check_quiet(1, "Fire", True, t + 30010)
        self.assertEqual(sent(), [])


class Cards(unittest.TestCase):
    def setUp(self):
        reset()

    def test_report_card(self):
        now = int(time.time())
        call("a", now - 30, ms=800, errs=1.0)
        call("b", now - 20, ms=5000, errs=3.0)
        call("c", now - 10, src=4002)
        r = reports.summary(now - 100, now + 1)
        a = r["card"][0]
        self.assertEqual((a["id"], a["calls"], a["kerchunks"], a["longest"], a["errs"], a["type"]), (4001, 2, 1, 5000, 2.0, "radio"))
        self.assertIsNone(r["card"][1]["errs"])
        self.assertIn("Most kerchunks: 4001 (1).", reports.as_text(r))

    def test_claude_only_sees_what_is_switched_on(self):
        now = int(time.time())
        core.q("INSERT INTO names(type,id,name) VALUES('radio',4001,'Engine 1'),('radio',4002,'Ham Harry')")
        call("a", now - 30, tgt=100)
        call("b", now - 20, src=4002, tgt=200)
        core.settings["watch"] = {"1": {"recap": False, "tgs": {"100": {"recap": True}}}}
        recaps.conf.update(recaps.DEFAULTS, on=True, key="k", budget=10.0)
        asked, real = [], recaps.ask
        recaps.ask = lambda system, text: asked.append(text) or "Nice."
        try:
            role = {"admin": True, "perms": [], "channels": None, "tgs": None, "keys": None}
            self.assertEqual(recaps.roast({"from": now - 100, "to": now + 1}, role), {"text": "Nice."})
            self.assertIn("Engine 1: 1 transmissions", asked[0])
            self.assertNotIn("Harry", asked[0])
            recaps.conf["names"] = False
            recaps.roast({"from": now - 100, "to": now + 1}, role)
            self.assertNotIn("Engine", asked[1])
            core.settings["watch"] = {}
            with self.assertRaises(core.Bad):
                recaps.roast({"from": now - 100, "to": now + 1}, role)
        finally:
            recaps.ask = real


@unittest.skipUnless(shutil.which("mosquitto") or os.path.exists("/usr/sbin/mosquitto"), "needs a broker")
class Mqtt(unittest.TestCase):
    def test_against_a_real_broker(self):
        d = tempfile.mkdtemp()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        with open(d + "/m.conf", "w") as f:
                f.write(f"listener {port} 127.0.0.1\nallow_anonymous true\n")
        broker = subprocess.Popen([shutil.which("mosquitto") or "/usr/sbin/mosquitto", "-c", d + "/m.conf"], stderr=subprocess.DEVNULL)
        time.sleep(.7)
        heard = []
        sub = subprocess.Popen(["mosquitto_sub", "-h", "127.0.0.1", "-p", str(port), "-t", "#", "-v"], stdout=subprocess.PIPE, text=True)
        threading.Thread(target=lambda: heard.extend(sub.stdout), daemon=True).start()
        try:
            reset()
            status, alarms = {1: {"calls": []}}, []
            mqtt.save({"on": True, "host": "127.0.0.1", "port": port, "discovery": True})
            mqtt.start(status, lambda i: "", lambda c: True, alarms)
            time.sleep(1.5)
            self.assertTrue(mqtt.state["ok"], mqtt.state)
            status[1] = {"calls": [{"src": 4001, "tgt": 100, "kind": "group", "enc": 0, "emergency": 0}]}
            alarms.append({})
            alerts.send("emergency", "EMERGENCY from Engine 1", "Fire", 1, named=True, radio_id=4001)
            time.sleep(1.5)
            mqtt.save({"on": False})
            time.sleep(1.5)
            text = "".join(heard)
            for part in ("convwatch/status online", '"state": "talking", "radio": "4001", "radio_id": 4001', "homeassistant/sensor/convwatch_channel_1/config",
                         "homeassistant/binary_sensor/convwatch_emergency/config", "convwatch/emergency ON", "convwatch/event/emergency", "convwatch/status offline"):
                self.assertIn(part, text)
            self.assertNotIn('"named"', text)
        finally:
            sent()
            sub.kill(), broker.kill(), sub.wait(), broker.wait()

    def test_a_saved_password_does_not_follow_a_new_address(self):
        mqtt.conf.update(mqtt.DEFAULTS, host="a.local", user="u", password="secret")
        mqtt.save({"host": "a.local", "user": "u"})
        self.assertEqual(mqtt.conf["password"], "secret")
        mqtt.save({"host": "b.local", "user": "u"})
        self.assertEqual(mqtt.conf["password"], "")
        self.assertNotIn("password", mqtt.shown())


if __name__ == "__main__":
    unittest.main()
