import array, math, os, sys, tempfile, threading, time, unittest
from unittest import mock

os.environ.setdefault("CONVWATCH_DATA", tempfile.mkdtemp())
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import offload, transcribe


class Helper(unittest.TestCase):
    def setUp(self):
        offload.forget()

    def test_only_the_paired_helper_is_let_in(self):
        self.assertFalse(offload.check("Bearer anything"))
        token = offload.pair()
        self.assertTrue(offload.check("Bearer " + token))
        for bad in ("Bearer " + token + "x", token, "", "Bearer "):
            self.assertFalse(offload.check(bad), bad)
        self.assertNotIn(token, str(offload.conf))  # only its hash is kept
        offload.pair()
        self.assertFalse(offload.check("Bearer " + token))

    def test_who_writes_the_transcripts(self):
        self.assertFalse(offload.takes_over())  # nothing paired
        offload.pair()
        self.assertFalse(offload.takes_over())  # paired, never seen: the Pi carries on
        offload.heard("server")
        self.assertTrue(offload.takes_over())
        offload.seen["at"] = time.time() - offload.GONE - 1
        self.assertFalse(offload.takes_over())
        offload.set_fallback(False)
        self.assertTrue(offload.takes_over())  # told to wait for it

    def test_results_only_for_work_that_was_handed_out(self):
        with mock.patch.object(transcribe, "finished") as finished:
            transcribe.done({"id": 999999, "words": [["x", 0, 1]], "took": 1})
        finished.assert_not_called()

    def test_dead_space_after_paging_tones_is_cut_and_times_still_match(self):
        tone = array.array("h", (int(8000 * math.sin(2 * math.pi * 707 * n / 8000)) for n in range(24000)))
        voice = array.array("h", ((n * 7919 % 4001) - 2000 for n in range(8000)))
        pcm = (tone + voice).tobytes()
        with mock.patch.object(transcribe, "has_voice", return_value=True), \
             mock.patch.object(transcribe, "listen", return_value=[["grass", 200, .9]]) as listen:
            words, _ = transcribe.make("program", "model", pcm, "")
        heard = listen.call_args[0][2]
        self.assertLess(len(heard), len(pcm) // 2)
        self.assertEqual(words[0][1], 200 + (len(pcm) - len(heard)) // 16)


    @unittest.skipUnless(os.name == "posix", "needs a shell")
    def test_the_helper_takes_the_recording_being_written_and_the_rest_of_the_queue(self):
        slow = os.path.join(tempfile.mkdtemp(), "slow")
        with open(slow, "w") as f:
            f.write("#!/bin/sh\nexec sleep 60\n")
        os.chmod(slow, 0o755)
        rows = [{"id": n, "uid": f"u{n}", "start": 0, "ms": 1000, "wav": "x", "kind": "group", "chan": 1, "src": 0, "tgt": 0, "to_radio": 0} for n in (2, 1)]
        left = list(rows)
        waiting = lambda: next((r for r in left if r["id"] not in transcribe.claimed), None)
        voice = array.array("h", ((n * 7919 % 4001) - 2000 for n in range(8000))).tobytes()
        transcribe.claimed.clear()
        with mock.patch.multiple(transcribe, waiting=waiting, ready=lambda: (slow, "model"), hint=lambda r: "", rec_path=lambda w: w,
                                 plain_audio=lambda p: voice, has_voice=lambda p: True, wanted=lambda: True, q=lambda *a: [],
                                 finished=mock.DEFAULT) as m:
            threading.Thread(target=transcribe.loop, daemon=True).start()
            transcribe.wake.set()
            for _ in range(200):
                if transcribe.running:
                    break
                time.sleep(.05)
            self.assertTrue(transcribe.running)  # this computer is writing number 2
            offload.pair()
            offload.heard("server")
            began = time.time()
            transcribe.hand_over()
            self.assertEqual(transcribe.job()["id"], 2)  # the one it was on
            self.assertEqual(transcribe.job()["id"], 1)  # and the one waiting
            for _ in range(100):
                if not transcribe.running:
                    break
                time.sleep(.05)
            time.sleep(.2)
            self.assertFalse(transcribe.running)
            self.assertLess(time.time() - began, 10)
            m["finished"].assert_not_called()  # nothing half done was saved
            self.assertEqual(transcribe.current.get("id"), 1)
            self.assertEqual((transcribe.state["step"], transcribe.state["error"]), ("helper", ""))


if __name__ == "__main__":
    unittest.main()
