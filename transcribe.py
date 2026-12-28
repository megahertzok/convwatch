"""Turns recordings into text on this computer. Audio is never sent anywhere.

The speech engine (whisper.cpp) and its model are downloaded once, when someone first turns this on, and checked against
speech.json. Calls wait in the "texts" table and are done newest first, at low priority, so radio decoding always wins.
"""
import array, collections, hashlib, http.client, json, os, re, shutil, subprocess, tempfile, threading, time, urllib.error, urllib.request, wave

import alerts, recaps, users
from core import DATA, P, Bad, live, log, names, plain_audio, q, read_json, rec_path, settings, write_private

HOME = os.environ.get("CONVWATCH_SPEECH", P("speech"))
LIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "speech.json")
MODELS = {"tiny": "tiny.en", "base": "base.en", "small": "small.en"}
GIVE_UP = 2 * 86400  # a computer that cannot keep up drops what is older than this
state = {"step": "off", "count": None, "error": "", "speed": None, "rate": None, "what": ""}
pace = [0.0, 0.0]  # seconds spent and seconds of audio, the older the less they count
recent = collections.deque(maxlen=6)  # what was finished since the program started
current = {}
wake = threading.Event()
retry_at = 0


def wanted():
    need = lambda r: r.get("text") or r.get("recap") and recaps.conf["on"]
    return any(need(c) or any(need(t) for t in c.get("tgs", {}).values()) for c in settings["watch"].values())


def add(call_id, asked=False):
    q("INSERT OR IGNORE INTO texts(call_id,at) VALUES(?,?)", call_id, int(time.time()))
    if asked:
        q("UPDATE texts SET text=NULL,at=? WHERE call_id=?", int(time.time()), call_id)
    wake.set()


def recorded(uid):
    """A recording was just tied to its call."""
    r = next(iter(q("SELECT id,chan,tgt,to_radio,ms FROM calls WHERE uid=?", uid)), None)
    tgt = r and (None if r["to_radio"] else r["tgt"])
    if r and (alerts.rule(r["chan"], tgt)["text"] or recaps.wants(r["chan"], tgt)):  # a recap is made from transcripts
        add(r["id"])


def info():
    return {**state, "waiting": q("SELECT COUNT(*) AS n FROM texts WHERE text IS NULL")[0]["n"], "wanted": wanted()}


WAITING = "FROM texts t JOIN calls c ON c.id=t.call_id WHERE t.text IS NULL"


def status(role):
    """How far behind it is. The numbers count everything, the calls listed are only those this role may see."""
    now, model = time.time(), settings["speech_model"]
    size = read_json(LIST, {}).get("files", {}).get(model, {})
    w = q(f"SELECT COUNT(*) AS n, COALESCE(SUM(c.ms),0) AS ms, MIN(c.start) AS oldest {WAITING}")[0]
    # What came in during the last hour tells whether it keeps up.
    came = q("SELECT COALESCE(SUM(c.ms),0) AS ms FROM texts t JOIN calls c ON c.id=t.call_id WHERE c.start>=?", int(now) - 3600)[0]["ms"] / 1000
    done = q("SELECT COUNT(*) AS n, COALESCE(SUM(at>=?),0) AS hour FROM texts WHERE text IS NOT NULL AND at>=?", int(now) - 3600, int(now) - 86400)[0]
    load = came * state["speed"] / 3600 if state["speed"] else None
    left = w["ms"] / 1000 * state["speed"] / (1 - load) if load is not None and load < .95 else None
    see, args = users.visible(role)
    cols = "id,start,ms,src,tgt,to_radio,proto,chan"
    mine = lambda ids: {r["id"]: r for r in q(f"SELECT {cols} FROM calls WHERE id IN ({users.marks(ids)}) AND {see}", *ids, *args)}
    cur, last = dict(current), list(recent)
    known = mine([x["id"] for x in last + ([cur] if cur else [])])
    line = q(f"SELECT {cols} FROM calls WHERE id IN (SELECT call_id FROM texts WHERE text IS NULL) AND id!=? AND {see} ORDER BY (SELECT at FROM texts WHERE call_id=calls.id) DESC, id DESC LIMIT 12", cur.get("id", 0), *args)
    return {**info(), "model": model, "bytes": size.get("bytes"), "installed": os.path.exists(os.path.join(HOME, size.get("name", "-"))),
            "retry": max(0, round(retry_at - now)) if state["step"] == "error" else 0, "audio": round(w["ms"] / 1000), "oldest": w["oldest"], "left": left and round(left), "load": load and round(load, 2),
            "hour": done["hour"], "day": done["n"], "now": {**known[cur["id"]], "for": round(now - cur["began"])} if cur.get("id") in known else None,
            "queue": line, "recent": [{**x, **known[x["id"]]} for x in reversed(last) if x["id"] in known]}


def skip():
    """Forget what is waiting. The recordings stay."""
    q("DELETE FROM texts WHERE text IS NULL")
    live.send({"t": "speech"})


# ---------------------------------------------------------------- the engine
def fast():
    """Newer processors get a build that uses their extra instructions."""
    try:
        have = set(re.search(r"^(?:flags|Features)\s*:\s*(.*)$", open("/proc/cpuinfo").read(), re.M)[1].split())
    except (OSError, TypeError):
        return False
    return {"avx2", "fma", "f16c", "bmi2"} <= have or {"asimddp", "asimdhp"} <= have


PIECE, SLOW = 4 << 20, 150_000  # bytes, and bytes a second


def fetch(item, url, dest):
    """Several connections at once, from two places if there are two. A crawling connection is dropped and picked up elsewhere,
    and what arrived is kept, also across restarts."""
    size, part, notes = item["bytes"], dest + ".part", dest + ".part.json"
    places = [url + "/" + item["name"]] + ([item["also"]] if item.get("also") else [])
    old = read_json(notes, {}) if os.path.exists(part) else {}
    pieces = old["pieces"] if old.get("sha256") == item["sha256"] else [[a, a, min(size, a + PIECE)] for a in range(0, size, PIECE)]  # start, reached, end
    if old.get("sha256") != item["sha256"]:
        with open(part, "wb") as f:
            f.truncate(size)
    mu, taken, bad, slow, fails, stop = threading.Lock(), set(), set(), collections.Counter(), [0], []
    done = lambda: sum(p[1] - p[0] for p in pieces)
    state.update(step="download", count=[done(), size], rate=None)

    def work(n):
        turn = n
        while not stop:
            with mu:
                k = next((k for k, p in enumerate(pieces) if p[1] < p[2] and k not in taken), None)
                if k is None:
                    return
                taken.add(k)
            p, src = pieces[k], [x for x in places if x not in bad][turn % max(1, len(places) - len(bad))]
            try:
                r = urllib.request.Request(src, headers={"User-Agent": "ConvWatch", "Range": f"bytes={p[1]}-{p[2] - 1}"})
                with urllib.request.urlopen(r, timeout=15) as got, open(part, "r+b", buffering=0) as f:
                    if got.status != 206:
                        raise OSError("no partial downloads here")
                    f.seek(p[1])
                    since, had = time.time(), p[1]
                    while p[1] < p[2] and not stop and (b := got.read(min(1 << 15, p[2] - p[1]))):
                        f.write(b)
                        p[1] += len(b)
                        fails[0] = 0
                        if (t := time.time() - since) > 8:
                            if (p[1] - had) / t < SLOW:
                                with mu:
                                    slow[src] += 1
                                    if slow[src] >= 3 and any(x not in bad and slow[x] < 3 for x in places if x != src):
                                        bad.add(src)
                                break  # a new connection often gets a better path
                            since, had = time.time(), p[1]
            except (OSError, ValueError, http.client.HTTPException) as e:
                with mu:
                    fails[0] += 1
                    slow[src] += 1
                    if slow[src] >= 3 and any(x not in bad and slow[x] < 3 for x in places if x != src):
                        bad.add(src)
                if fails[0] > 24:
                    stop.append(e)
                time.sleep(min(5, .5 * fails[0]))
            finally:
                with mu:
                    taken.discard(k)
            turn += 1

    crew = [threading.Thread(target=work, args=(n,), daemon=True) for n in range(6)]
    for t in crew:
        t.start()
    marks = collections.deque(maxlen=8)
    while any(t.is_alive() for t in crew):
        time.sleep(1)
        now = done()
        marks.append((time.time(), now))
        if len(marks) > 1:
            state["rate"] = round((now - marks[0][1]) / (marks[-1][0] - marks[0][0]))
        state["count"] = [now, size]
        write_private(notes, json.dumps({"sha256": item["sha256"], "pieces": pieces}))
        live.send({"t": "speech"})
    if stop:
        raise OSError(str(stop[0]))
    h = hashlib.sha256()
    with open(part, "rb") as f:
        while (b := f.read(1 << 20)):
            h.update(b)
    os.remove(notes)
    if h.hexdigest() != item["sha256"]:
        os.remove(part)
        item.pop("also", None)  # the second place may hold another version, so next time use only the first
        raise Bad("The download does not match its checksum.")
    os.replace(part, dest)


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
        state["what"] = "engine"
        fetch(files[arch], d["url"], pack)
        os.makedirs(tools, exist_ok=True)
        subprocess.run(["tar", "-xJf", pack, "-C", tools], check=True, capture_output=True)
        os.remove(pack)
    if not os.path.exists(path):
        state["what"] = "model"
        fetch(files[model], d["url"], path)
    for x in os.listdir(HOME):  # models someone tried before
        if ".bin" in x and x != files[model]["name"]:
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
            rows = q("SELECT c.id,c.uid,c.start,c.wav,c.ms,c.chan,c.src,c.tgt,c.to_radio FROM texts t JOIN calls c ON c.id=t.call_id WHERE t.text IS NULL ORDER BY t.at DESC, c.id DESC LIMIT 1")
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
                current.update(id=r["id"], began=begun)
                live.send({"t": "speech"})
                pcm = plain_audio(path) if path else b""
                words = listen(program, model, pcm, hint(r)) if len(pcm) > 8000 else []
                took = time.time() - begun
                if len(pcm) > 8000:
                    pace[:] = pace[0] * .95 + took, pace[1] * .95 + len(pcm) / 16000
                    state["speed"] = round(pace[0] / pace[1], 2)
                recent.append({"id": r["id"], "took": round(took, 1), "after": round(time.time() - r["start"] - (r["ms"] or 0) / 1000), "words": len(words)})
                q("UPDATE texts SET text=?,words=?,at=? WHERE call_id=?", " ".join(w[0] for w in words), json.dumps(words), int(time.time()), r["id"])
                alerts.check_call(r["uid"])
                live.send({"t": "calls"})
            except Exception as e:  # a full disk, no internet or one odd file must not end the thread
                log("speech:", repr(e))
                state.update(step="error", count=None, error=str(e) if isinstance(e, Bad) else "The download failed. Check this computer's internet connection." if isinstance(e, OSError) else "Something went wrong. It tries again in a few minutes.")
                live.send({"t": "speech"})
                retry_at = time.time() + 300
                break
            finally:
                current.clear()


def again():
    """The settings changed: look right away, even after an error."""
    global retry_at
    retry_at, state["step"] = 0, "off" if state["step"] in ("error", "ready") else state["step"]
    wake.set()
