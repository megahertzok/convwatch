"""Tone pairs with their own destinations, switches that keep their settings, recap length, colors and task logs."""
import json, os, sys, tempfile, unittest

os.environ["CONVWATCH_DATA"] = tempfile.mkdtemp()
for name in [os.path.splitext(f)[0] for f in os.listdir(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))) if f.endswith(".py")]:
    sys.modules.pop(name, None)  # another test file may have loaded these with its own empty folder
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import server
core, alerts, mqtt, recaps = server.core, server.alerts, server.mqtt, server.recaps


def place(pid, **more):
    return {"id": pid, "kind": "ntfy", "name": pid, "on": True, "events": ["emergency"], "chans": None, "short": False, "days": None, "from": None, "to": None, **more}


class Tones(unittest.TestCase):
    def setUp(self):
        for t in ("calls", "texts", "names2"):
            core.q(f"DELETE FROM {t}")
        core.settings.update(channels=[{**core.CHANNEL, "id": 1, "name": "Fire", "mode": "analog", "frequency_mhz": 453.1}])
        alerts.places[:] = [place("chief"), place("crew", events=["tone"])]
        alerts.pairs.clear()
        alerts.told.clear()
        while not alerts.outbox.empty():
            alerts.outbox.get()

    def told(self, tone):
        alerts.told.clear()
        alerts.toned(1, tone, 1000)
        event, _, _, chan, _, facts = alerts.outbox.get()
        return [p["id"] for p in alerts.places if alerts.wants(p, event, chan, facts)]

    def test_a_typed_pair_is_the_one_the_decoder_reports(self):
        key = alerts.save_tone({"a": "349", "b": "434", "name": "Station 1"})
        self.assertEqual(key, alerts.tone_key("349.0/433.7"))
        self.assertEqual(alerts.tone_of(key), "349.0/433.7")
        self.assertEqual(alerts.tone_of(alerts.save_tone({"a": 1050, "name": "Weather"})), "1050.0")

    def test_same_list_as_the_decoder(self):
        with open(os.path.join(os.path.dirname(server.__file__), "native", "tones.c")) as f:
            reeds = f.read().split("REEDS[] = {")[1].split("}")[0]
        self.assertEqual([float(x) for x in reeds.split(",")], alerts.REEDS)

    def test_who_is_told(self):
        self.assertEqual(self.told("349.0/433.7"), ["crew"])
        alerts.save_tone({"a": 349, "b": 433.7, "name": "Station 1", "to": ["chief"]})
        self.assertEqual(self.told("349.0/433.7"), ["chief"])
        self.assertEqual(self.told("330.5/433.7"), ["crew"])
        key = alerts.tone_key("349.0/433.7")
        alerts.save_tone({"key": key, "a": 349, "b": 433.7, "name": "Station 1", "to": []})
        self.assertEqual(self.told("349.0/433.7"), [])

    def test_a_removed_destination_does_not_silence_a_pair(self):
        alerts.save_tone({"a": 349, "b": 433.7, "name": "Station 1", "to": ["chief"]})
        alerts.remove_place("chief")
        self.assertEqual(self.told("349.0/433.7"), ["crew"])

    def test_the_choice_of_destinations_stays_out_of_messages(self):
        alerts.save_tone({"a": 349, "b": 433.7, "name": "Station 1", "to": ["chief"]})
        mqtt.conf["on"] = True
        try:
            mqtt.events.clear()
            alerts.toned(1, "349.0/433.7", 1000)
            self.assertNotIn("only", mqtt.events[-1])
        finally:
            mqtt.conf["on"] = False

    def test_editing_and_removing(self):
        key = alerts.save_tone({"a": 349, "b": 433.7, "name": "Station 1"})
        with self.assertRaises(core.Bad):
            alerts.save_tone({"a": 349, "b": 433.7, "name": "Again"})
        moved = alerts.save_tone({"key": key, "a": 330.5, "b": 433.7, "name": "Station 1"})
        self.assertEqual([t["key"] for t in alerts.tone_list()], [moved])
        alerts.remove_tone(moved)
        self.assertEqual(alerts.tone_list(), [])
        for bad in ({"a": 100}, {"a": 349, "b": 349}, {"a": "x"}):
            with self.assertRaises(core.Bad):
                alerts.save_tone(bad)

    def test_heard_pairs_are_listed(self):
        core.q("INSERT INTO calls(uid,start,end,chan,kind,proto,sig,tone) VALUES('t',5,6,1,'signal','Analog','tones','349.0/433.7')")
        self.assertEqual([(t["tone"], t["heard"], t["last"], t["name"]) for t in alerts.tone_list()], [("349.0/433.7", 1, 5, "")])


class Switches(unittest.TestCase):
    def test_mqtt_off_keeps_the_broker(self):
        mqtt.conf.update(on=True, host="broker", user="u", password="secret")
        mqtt.save({"on": False})
        self.assertEqual((mqtt.conf["on"], mqtt.conf["host"], mqtt.conf["password"]), (False, "broker", "secret"))

    def test_recaps_off_keeps_the_key(self):
        was = dict(recaps.conf)
        try:
            recaps.conf.update(on=True, key="sk-ant-" + "x" * 30, budget=3, length="long")
            recaps.save({"on": False})
            self.assertEqual((recaps.conf["on"], recaps.conf["budget"], recaps.conf["length"], bool(recaps.conf["key"])), (False, 3, "long", True))
        finally:
            recaps.conf.clear()
            recaps.conf.update(was)


class Recaps(unittest.TestCase):
    def test_length_reaches_the_request_and_the_limit(self):
        was, post, seen = dict(recaps.conf), alerts.post, []

        def answer(url, body, **_):
            seen.append(body)
            return {"content": [{"type": "text", "text": "Title\n\nFirst thing. Second thi"}], "stop_reason": "max_tokens", "usage": {"input_tokens": 1, "output_tokens": 1}}
        alerts.post = answer
        try:
            recaps.conf.update(key="sk-ant-" + "x" * 30, budget=5.0, pace=False)
            for length, (words, most) in recaps.LENGTHS.items():
                recaps.conf["length"] = length
                out = recaps.ask(recaps.prompt(), "log", most)
                self.assertIn(words, seen[-1]["system"])
                self.assertEqual(seen[-1]["max_tokens"], most)
            self.assertEqual(out, "Title\n\nFirst thing. (The recap reached its longest length here.)")
        finally:
            alerts.post = post
            recaps.conf.clear()
            recaps.conf.update(was)


class Colors(unittest.TestCase):
    def test_only_real_colors(self):
        s = core.clean_settings({"accent": "custom", "color": "#8B0000", "tint": ""})
        self.assertEqual((s["accent"], s["color"], s["tint"]), ("custom", "#8b0000", ""))
        for bad in ({"color": "red"}, {"color": ""}, {"tint": "#12345"}, {"color": "#fff;}"}):
            with self.assertRaises(core.Bad):
                core.clean_settings(bad)


class Logs(unittest.TestCase):
    def test_filed_logs_and_the_last_one_from_before(self):
        was, server.ADMIN = server.ADMIN, tempfile.mkdtemp()
        try:
            self.assertEqual(server.task_history(), [])
            with open(server.ADMIN + "/log.txt", "w") as f:
                f.write("built")
            with open(server.ADMIN + "/status.json", "w") as f:
                json.dump({"state": "done", "action": "update"}, f)
            self.assertEqual([(r["id"], r["action"]) for r in server.task_history()], [("0", "update")])
            os.mkdir(server.ADMIN + "/logs")
            for n in (5, 100):
                with open(f"{server.ADMIN}/logs/{n}.json", "w") as f:
                    json.dump({"action": "update", "state": "done", "began": n, "text": "secret"}, f)
            rows = server.task_history()
            self.assertEqual([r["id"] for r in rows], ["100", "5"])
            self.assertNotIn("text", rows[0])
        finally:
            server.ADMIN = was


if __name__ == "__main__":
    unittest.main()
