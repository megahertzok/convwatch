"""Turns recordings into text on this computer. Audio is never sent anywhere.

The speech engine (whisper.cpp) and its model are downloaded once, when someone first turns this on, and checked against
speech.json. Calls wait in the "texts" table and are done newest first, at low priority, so radio decoding always wins.
"""
import array, hashlib, json, os, re, shutil, subprocess, tempfile, threading, time, urllib.request, wave

import alerts
from core import DATA, P, Bad, live, log, names, plain_audio, q, read_json, rec_path, settings

HOME = os.environ.get("CONVWATCH_SPEECH", P("speech"))
LIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "speech.json")
MODELS = {"tiny": "tiny.en", "base": "base.en", "small": "small.en"}
GIVE_UP = 2 * 86400  # a computer that cannot keep up drops what is older than this
state = {"step": "off", "count": None, "error": "", "speed": None}
wake = threading.Event()
retry_at = 0


def wanted():
    return any(c.get("text") or any(t.get("text") for t in c.get("tgs", {}).values()) for c in settings["watch"].values())


def add(call_id, asked=False):
    q("INSERT OR IGNORE INTO texts(call_id,at) VALUES(?,?)", call_id, int(time.time()))
    if asked:
        q("UPDATE texts SET text=NULL,at=? WHERE call_id=?", int(time.time()), call_id)
    wake.set()


def recorded(uid):
    """A recording was just tied to its call."""
    r = next(iter(q("SELECT id,chan,tgt,to_radio,ms FROM calls WHERE uid=?", uid)), None)
    if r and alerts.rule(r["chan"], None if r["to_radio"] else r["tgt"])["text"]:
        add(r["id"])


def info():
    return {**state, "waiting": q("SELECT COUNT(*) AS n FROM texts WHERE text IS NULL")[0]["n"], "wanted": wanted()}


# ---------------------------------------------------------------- the engine
def fast():
    """Newer processors get a build that uses their extra instructions."""
    try:
        have = set(re.search(r"^(?:flags|Features)\s*:\s*(.*)$", open("/proc/cpuinfo").read(), re.M)[1].split())
    except (OSError, TypeError):
        return False
    return {"avx2", "fma", "f16c", "bmi2"} <= have or {"asimddp", "asimdhp"} <= have


def fetch(item, url, dest):
    state.update(step="download", count=[0, item["bytes"]])
    live.send({"t": "speech"})
    h, n, said = hashlib.sha256(), 0, time.time()
    with urllib.request.urlopen(urllib.request.Request(url + "/" + item["name"], headers={"User-Agent": "ConvWatch"}), timeout=30) as r, open(dest + ".part", "wb") as f:
        while (b := r.read(1 << 18)):
            h.update(b)
            f.write(b)
            n += len(b)
            state["count"] = [n, item["bytes"]]
            if time.time() - said > 1:
                said = time.time()
                live.send({"t": "speech"})
    if h.hexdigest() != item["sha256"]:
        os.remove(dest + ".part")
        raise Bad("The download does not match its checksum.")
    os.replace(dest + ".part", dest)


def ready():
    """Returns (program, model), downloading whatever is missing."""
    d, arch, model = read_json(LIST, {}), os.uname().machine, settings["speech_model"]
    files = d.get("files", {})
    if arch not in files:
        raise Bad(f"Transcripts are not available for this type of computer ({arch}).")
    tools = os.path.join(HOME, files[arch]["sha256"][:12])
    program, path = os.path.join(tools, "speech", "whisper-fast" if fast() else "whisper-plain"), os.path.join(HOME, files[model]["name"])
    if os.path.exists(program) and os.path.exists(path):
        return program, path
    os.makedirs(HOME, exist_ok=True)
    if shutil.disk_usage(HOME).free < files[model]["bytes"] + 5e8:
        raise Bad("There is not enough free space for the speech model.")
    if not os.path.exists(program):
        pack = os.path.join(HOME, "tools.tar.xz")
        fetch(files[arch], d["url"], pack)
        os.makedirs(tools, exist_ok=True)
        subprocess.run(["tar", "-xJf", pack, "-C", tools], check=True, capture_output=True)
        os.remove(pack)
    if not os.path.exists(path):
        fetch(files[model], d["url"], path)
    for x in os.listdir(HOME):  # models someone tried before
        if x.endswith(".bin") and x != files[model]["name"]:
            os.remove(os.path.join(HOME, x))
    state["count"] = None
    return program, path


def hint(r):
    """Names the model should expect. It spells "Engine 1" right far more often when it has seen it."""
    n = names()
    chan = next((c["name"] for c in settings["channels"] if c["id"] == r["chan"]), "")
    heard = q("SELECT src,MAX(id) AS i FROM calls WHERE chan=? AND src>0 AND proto!='Analog' GROUP BY src ORDER BY i DESC LIMIT 25", r["chan"])
    words = [settings["speech_words"], chan, "" if r["to_radio"] else n["tg"].get(r["tgt"], ""), n["radio"].get(r["src"], "")] + [n["radio"].get(x["src"], "") for x in heard]
    return "Two-way radio traffic. " + ", ".join(dict.fromkeys(w for w in words if w))[:600] + "."


def read_words(d):
    """whisper.cpp's tokens to words: [text, start in ms, confidence 0 to 1]."""
    out = []
    for part in d.get("transcription", []):
        if re.fullmatch(r"\s*(\[.*\]|\(.*\)|\*.*\*|[\W_]*)\s*", part.get("text", "")):
            continue  # [BLANK_AUDIO], (static) and the like
        for t in part.get("tokens", []):
            text = re.sub(r"<\|.*?\|>", "", t["text"])
            if text.startswith("[_") or not text.strip():
                continue
            at = t["t_dtw"] * 10 if t.get("t_dtw", -1) >= 0 else t["offsets"]["from"]
            if text[0] == " " or not out:
                out.append([text.strip(), at, t.get("p", 1)])
            else:
                out[-1][0] += text
                out[-1][2] = min(out[-1][2], t.get("p", 1))
    if re.sub(r"\W+", " ", " ".join(w[0] for w in out)).strip().lower() in ("you", "thank you", "thanks for watching", "bye"):
        return []  # what the model says when it hears nothing
    last = 0
    for w in out:  # never backwards, or the highlight would jump
        w[1] = last = max(last, int(w[1]))
        w[2] = round(w[2], 2)
    return out


def listen(program, model, pcm, prompt):
    ms = len(pcm) // 16
    x = array.array("h", pcm[:len(pcm) // 2 * 2])
    up = array.array("h", bytes(len(x) * 4))  # 8 to 16 kHz
    up[::2] = x
    up[1::2] = array.array("h", ((a + b) >> 1 for a, b in zip(x, x[1:] + x[-1:])))
    with tempfile.TemporaryDirectory(dir=DATA) as d:
        with wave.open(d + "/a.wav", "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(16000)
            f.writeframes(up.tobytes())
        # The model normally looks at 30 seconds whatever the length. Shorter calls are given less to look at, which saves most of the time.
        context = 0 if ms > 25000 else max(400, ms * 50 // 1000 + 150)
        name = MODELS[settings["speech_model"]]
        r = subprocess.run(["nice", "-n", "15", program, "-m", model, "-f", d + "/a.wav", "-l", "en", "-t", str(max(1, min(3, (os.cpu_count() or 2) - 1))),
                            "-ac", str(context), "-dtw", name, "-nfa", "-sns", "-ojf", "-of", d + "/out", "-np", "--prompt", prompt],
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=1800)
        if r.returncode:
            raise Bad("The speech engine stopped: " + (r.stderr.decode("utf-8", "replace").strip().splitlines() or ["no reason given"])[-1][:200])
        return read_words(json.loads(open(d + "/out.json", "rb").read().decode("utf-8", "replace")))


def loop():
    global retry_at
    while True:
        wake.wait(5)
        wake.clear()
        q("DELETE FROM texts WHERE text IS NULL AND at<?", int(time.time()) - GIVE_UP)
        while True:
            rows = q("SELECT c.id,c.uid,c.wav,c.ms,c.chan,c.src,c.tgt,c.to_radio FROM texts t JOIN calls c ON c.id=t.call_id WHERE t.text IS NULL ORDER BY t.at DESC, c.id DESC LIMIT 1")
            if not rows and not (wanted() and state["step"] == "off"):
                if state["step"] == "work":
                    state["step"] = "ready"
                break
            if time.time() < retry_at:
                break
            try:
                program, model = ready()
                state.update(step="work" if rows else "ready", error="")
                live.send({"t": "speech"})
                if not rows:
                    break
                r = rows[0]
                path, begun = rec_path(r["wav"]), time.time()
                pcm = plain_audio(path) if path else b""
                words = listen(program, model, pcm, hint(r)) if len(pcm) > 8000 else []
                if len(pcm) > 32000:
                    now = (time.time() - begun) / (len(pcm) / 16000)
                    state["speed"] = round(now if state["speed"] is None else state["speed"] * .8 + now * .2, 2)
                q("UPDATE texts SET text=?,words=?,at=? WHERE call_id=?", " ".join(w[0] for w in words), json.dumps(words), int(time.time()), r["id"])
                alerts.check_call(r["uid"])
                live.send({"t": "calls"})
            except Exception as e:  # a full disk, no internet or one odd file must not end the thread
                log("speech:", repr(e))
                state.update(step="error", count=None, error=str(e) if isinstance(e, Bad) else "The download failed. Check this computer's internet connection." if isinstance(e, OSError) else "Something went wrong. It tries again in a few minutes.")
                live.send({"t": "speech"})
                retry_at = time.time() + 300
                break


def again():
    """The settings changed: look right away, even after an error."""
    global retry_at
    retry_at, state["step"] = 0, "off" if state["step"] in ("error", "ready") else state["step"]
    wake.set()
