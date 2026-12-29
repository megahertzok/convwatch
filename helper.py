#!/usr/bin/env python3
"""Makes ConvWatch's transcripts on a faster computer.

It connects to the Pi, takes the recordings waiting for a transcript, writes down what it hears and sends back the words.
The Pi never connects to this computer, so nothing here has to be opened up. Audio stays on your own network.
"""
import argparse, base64, hashlib, http.client, json, os, socket, ssl, sys, time
from urllib.parse import urlsplit

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.environ.get("CONVWATCH_HELPER_HOME") or os.environ.get("STATE_DIRECTORY") or os.path.expanduser("~/.convwatch-helper")


class Refused(Exception):
    pass


class Pi:
    """The Pi, at whichever of its addresses answers. Its certificate is its own, so it is checked by fingerprint."""

    def __init__(self, code):
        try:
            kind, data = code.strip().split(".", 1)
            d = json.loads(base64.urlsafe_b64decode(data))
            assert kind == "cw1"
            self.urls, self.fingerprint, self.token = list(d["u"]), str(d["f"]), str(d["t"])
        except (ValueError, KeyError, TypeError, AssertionError):
            sys.exit("That is not a pairing code. Copy the whole line, starting with cw1.")
        self.link = None

    def connect(self):
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.check_hostname, context.verify_mode = False, ssl.CERT_NONE  # replaced by the fingerprint below
        problems = []
        for url in list(self.urls):
            u = urlsplit(url)
            link = http.client.HTTPSConnection(u.hostname, u.port, timeout=30, context=context)
            try:
                link.connect()
                if hashlib.sha256(link.sock.getpeercert(binary_form=True)).hexdigest() != self.fingerprint:
                    problems.insert(0, f"{url} answered, but it is not the computer this pairing code was made for")
                    link.close()
                    continue
                link.auto_open = 0  # never reconnect without checking again
                self.urls.remove(url)
                self.urls.insert(0, url)
                return link
            except OSError as e:
                link.close()
                problems.append(f"{url}: {e}")
        raise OSError(problems[0] if problems else "the pairing code holds no address")

    def ask(self, path, body):
        fresh = self.link is None
        try:
            self.link = self.link or self.connect()
            self.link.request("POST", path, json.dumps(body), {"Content-Type": "application/json", "Authorization": "Bearer " + self.token})
            r = self.link.getresponse()
            data = r.read()
        except (OSError, http.client.HTTPException) as e:
            self.close()
            if fresh:
                raise OSError(str(e))
            return self.ask(path, body)  # an idle connection had gone
        if r.status in (403, 404):
            raise Refused("The Pi refused this helper. Make a new pairing code on the Pi and install it again.")
        if r.status != 200:
            raise OSError(f"the Pi answered {r.status}")
        return json.loads(data)

    def close(self):
        if self.link:
            self.link.close()
        self.link = None


def main():
    p = argparse.ArgumentParser(description="Make ConvWatch's transcripts on this computer.")
    p.add_argument("--code-file", default=os.path.join(HOME, "code"), help="file holding the pairing code from the Pi")
    p.add_argument("--model", default=os.environ.get("MODEL") or "small", choices=("tiny", "base", "small"))
    p.add_argument("--threads", type=int, default=int(os.environ.get("THREADS") or 0) or max(1, (os.cpu_count() or 2) - 1))
    a = p.parse_args()
    try:
        with open(a.code_file, encoding="ascii") as f:
            pi = Pi(f.read())
    except OSError as e:
        sys.exit(f"Cannot read the pairing code: {e}")
    # The same transcript code the Pi uses, keeping its files here.
    os.makedirs(HOME, exist_ok=True)
    os.environ["CONVWATCH_DATA"] = HOME
    sys.path.insert(0, HERE)
    import transcribe
    transcribe.settings["speech_model"], transcribe.THREADS = a.model, a.threads
    name, said, program = socket.gethostname()[:60], "", None

    def say(text):
        nonlocal said
        if text != said:
            print(text, flush=True)
            said = text

    while True:
        try:
            if program is None:
                say(f"Getting the speech engine and the {a.model} model, if they are not here yet.")
                program, model = transcribe.ready()
                say("Ready.")
            job = pi.ask("/api/helper/job", {"name": name}).get("job")
            say("Connected to the Pi.")
            if not job:
                time.sleep(2)
                continue
            began, result = time.time(), {"name": name, "id": job["id"]}
            try:
                words, heard = transcribe.make(program, model, base64.b64decode(job["audio"]), job["prompt"])
                result.update(words=words, heard=heard, took=round(time.time() - began, 2))
            except Exception as e:  # the Pi must hear about it, or the call waits ten minutes
                result["error"] = repr(e)[:200]
                print("Could not do one recording:", result["error"], flush=True)
            pi.ask("/api/helper/done", result)
        except Refused as e:
            say(str(e))
            pi.close()
            time.sleep(60)
        except KeyboardInterrupt:
            return
        except Exception as e:  # the Pi restarting or the network dropping must not end the helper
            say(f"Trouble, trying again: {e}")
            pi.close()
            time.sleep(10)


if __name__ == "__main__":
    main()
