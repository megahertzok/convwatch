"""Turns recordings into text on this computer. Audio is never sent anywhere.

The speech engine (whisper.cpp) and its model are downloaded once, when someone first turns this on, and checked against
speech.json. Calls wait in the "texts" table and are done newest first, at low priority, so radio decoding always wins.
Earlier recordings someone asked for ("back") wait until there is nothing newer to do.
"""
import array, base64, collections, hashlib, http.client, json, math, operator, os, re, shutil, subprocess, tempfile, threading, time, urllib.error, urllib.request, wave

import alerts, morse, offload, recaps, users
from core import DATA, P, Bad, hide, live, log, names, plain_audio, q, read_json, rec_path, ring, settings, write_private

HOME = os.environ.get("CONVWATCH_SPEECH", P("speech"))
LIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "speech.json")
MODELS = {"tiny": "tiny.en", "base": "base.en", "small": "small.en"}
GIVE_UP = 2 * 86400  # a computer that cannot keep up drops what is older than this
state = {"step": "off", "count": None, "error": "", "speed": None, "rate": None, "what": ""}
writer = None  # whose speed that is: (a helper, model)
pace = [0.0, 0.0]  # seconds spent and seconds of audio, the older the less they count
recent = collections.deque(maxlen=6)  # what was finished since the program started
current = {}
wake, keyed = threading.Event(), threading.Event()  # there is something to transcribe, and to search for Morse
retry_at = 0
THREADS = None  # the helper on another computer may use more
claimed, failed = {}, collections.Counter()  # calls a helper is working on, and how often one went wrong
running = []  # the speech engine, while it runs


def wanted():
    need = lambda r: r.get("text") or r.get("recap") and recaps.conf["on"]
    return any(need(c) or any(need(t) for t in c.get("tgs", {}).values()) for c in settings["watch"].values()) or \
        any(alerts.wants_words(p) for p in list(alerts.places)) and bool(alerts.tone_list())  # not before there are tones to follow


def add(call_id, asked=False):
    q("INSERT OR IGNORE INTO texts(call_id,at) VALUES(?,?)", call_id, int(time.time()))
    if asked:
        q("UPDATE texts SET text=NULL,back=0,at=? WHERE call_id=?", int(time.time()), call_id)
    wake.set()


def recorded(uid):
    """A recording was just tied to its call."""
    keyed.set()
    r = next(iter(q("SELECT id,chan,tgt,to_radio,ms FROM calls WHERE uid=?", uid)), None)
    tgt = r and (None if r["to_radio"] else r["tgt"])
    if r and (follows_rule(r["chan"], tgt) or alerts.needs_text(r)):
        add(r["id"])


def busy():
    """The share of its time that new calls take, from the last hour. None while its speed is not known."""
    came = q("SELECT COALESCE(SUM(c.ms),0) AS ms FROM texts t JOIN calls c ON c.id=t.call_id WHERE c.start>=? AND NOT t.back", int(time.time()) - 3600)[0]["ms"] / 1000
    return came * state["speed"] / 3600 if state["speed"] else None


def timed(took, seconds):
    """Remember how fast the writer is. Another computer or another model starts from nothing."""
    global writer
    now = (state["step"] == "helper", settings["speech_model"])
    if now != writer:
        writer, pace[:] = now, [0.0, 0.0]
    pace[:] = pace[0] * .95 + took, pace[1] * .95 + seconds
    state["speed"] = round(pace[0] / pace[1], 2)


def time_it(program, model):
    """Time one recording that is already here, so the page can say how long earlier recordings will take before anyone asks for them."""
    if state["speed"] and writer == (False, settings["speech_model"]):
        return
    state["speed"] = None
    for r in q("SELECT id,wav,ms,chan,src,tgt,to_radio FROM calls WHERE wav IS NOT NULL AND ms BETWEEN 4000 AND 15000 AND NOT sealed ORDER BY id DESC LIMIT 8"):
        path = rec_path(r["wav"])
        pcm = without_tones(plain_audio(path)) if path else b""
        if has_voice(pcm):
            begun = time.time()
            listen(program, model, pcm, hint(r))
            timed(time.time() - begun, len(pcm) / 16000)
            live.send({"t": "speech"})
            return


def follows_rule(chan, tgt):
    return alerts.rule(chan, tgt)["text"] or recaps.wants(chan, tgt)  # a recap is made from transcripts


def earlier(hours):
    """Recordings of the last so many hours that have no transcript, on the channels and talkgroups that get one now."""
    rows = q("""SELECT c.id,c.chan,c.tgt,c.to_radio,c.start,c.ms FROM calls c LEFT JOIN texts t ON t.call_id=c.id
                WHERE c.wav IS NOT NULL AND c.start>=? AND t.call_id IS NULL ORDER BY c.id""", int(time.time()) - hours * 3600)
    keep = {}  # few rules, many calls
    for k in {(r["chan"], None if r["to_radio"] else r["tgt"]) for r in rows}:
        keep[k] = follows_rule(*k)
    return [r for r in rows if keep[r["chan"], None if r["to_radio"] else r["tgt"]]]


def count_earlier(hours):
    rows = earlier(hours)
    seconds = sum(r["ms"] or 0 for r in rows) / 1000
    load = busy()
    slow = load is not None and load >= .95  # new calls alone keep it busy, so it would never get to these
    return {"calls": len(rows), "audio": round(seconds), "slow": slow, "work": round(seconds * state["speed"] / (1 - load)) if load is not None and not slow else None}


def add_earlier(hours):
    rows, now = earlier(hours), int(time.time())
    for i in range(0, len(rows), 400):
        part = [r["id"] for r in rows[i:i + 400]]
        q(f"INSERT OR IGNORE INTO texts(call_id,at,back) VALUES {','.join(['(?,?,1)'] * len(part))}", *[v for c in part for v in (c, now)])
    again()
    live.send({"t": "speech"})
    return len(rows)


def paged(chan):
    """Tones were just heard. Their own call can be over by then, so look at what is already recorded."""
    for r in alerts.after_tones(chan):
        if r["wav"] and not r["queued"] and alerts.needs_text({**r, "chan": chan}):
            add(r["id"])


def info():
    return {**state, "waiting": q("SELECT COUNT(*) AS n FROM texts WHERE text IS NULL")[0]["n"], "wanted": wanted()}


WAITING = "FROM texts t JOIN calls c ON c.id=t.call_id WHERE t.text IS NULL"


def status(role):
    """How far behind it is. The numbers count everything, the calls listed are only those this role may see."""
    now, model = time.time(), settings["speech_model"]
    size = read_json(LIST, {}).get("files", {}).get(model, {})
    w = q(f"SELECT COUNT(*) AS n, COALESCE(SUM(c.ms),0) AS ms, MIN(CASE WHEN t.back THEN NULL ELSE c.start END) AS oldest, COALESCE(SUM(t.back),0) AS back {WAITING}")[0]
    done = q("SELECT COUNT(*) AS n, COALESCE(SUM(at>=?),0) AS hour FROM texts WHERE text IS NOT NULL AND at>=?", int(now) - 3600, int(now) - 86400)[0]
    load = busy()
    left = w["ms"] / 1000 * state["speed"] / (1 - load) if load is not None and load < .95 else None
    see, args = users.visible(role)
    cols = "id,start,ms,src,tgt,to_radio,proto,chan"
    mine = lambda ids: {r["id"]: r for r in q(f"SELECT {cols} FROM calls WHERE id IN ({users.marks(ids)}) AND {see}", *ids, *args)}
    cur, last = dict(current), list(recent)
    known = mine([x["id"] for x in last + ([cur] if cur else [])])
    line = q(f"SELECT {cols} FROM calls WHERE id IN (SELECT call_id FROM texts WHERE text IS NULL) AND id!=? AND {see} ORDER BY (SELECT back FROM texts WHERE call_id=calls.id), (SELECT at FROM texts WHERE call_id=calls.id) DESC, id DESC LIMIT 12", cur.get("id", 0), *args)
    return {**info(), "helper": offload.shown(), "model": model, "bytes": size.get("bytes"), "installed": os.path.exists(os.path.join(HOME, size.get("name", "-"))),
            "retry": max(0, round(retry_at - now)) if state["step"] == "error" else 0, "audio": round(w["ms"] / 1000), "oldest": w["oldest"], "earlier": w["back"], "left": left and round(left), "load": load and round(load, 2),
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


def fetch(item, url, dest, state=state):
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
    expect = ", ".join(dict.fromkeys(w for w in words if w))[:600]
    return "Two-way radio traffic." + (f" {expect}." if expect else "")  # a stray " ." makes the model hear nothing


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


def without_tones(pcm):
    """Silence steady tones: paging pairs, long alert tones and courtesy beeps make the model invent words.

    One steady sine wave obeys x[n] + x[n-2] = a * x[n-1]. A block that nearly does, and keeps the same pitch for 0.4
    seconds, is a tone. Speech has many pitches at once and does not hold still. The audio comes back the same length,
    so word times still match.
    """
    x, size = array.array("h", pcm[:len(pcm) // 2 * 2]), 256
    pitch = []
    for start in range(0, len(x), size):
        f = x[start:start + size]
        both, mid = [p + r for p, r in zip(f, f[2:])], f[1:-1]
        power, own = sum(v * v for v in mid), 0
        if len(f) > 8 and power / len(f) > 150 ** 2:
            a = sum(p * r for p, r in zip(both, mid)) / power
            if abs(a) < 1.99 and sum((p - a * r) ** 2 for p, r in zip(both, mid)) < .06 * power:
                own = math.acos(a / 2) * 8000 / (2 * math.pi)
        pitch.append(own)
    tone, i = set(), 0
    while i < len(pitch):
        j = i + 1
        while pitch[i] and j < len(pitch) and abs(pitch[j] - pitch[i]) <= max(6, pitch[i] * .012):
            j += 1
        if pitch[i] and j - i >= 12:
            tone.update(range(max(0, i - 1), min(len(pitch), j + 1)))  # the edges are half tone
        i = j
    for k in tone:
        x[k * size:(k + 1) * size] = array.array("h", bytes(2 * len(x[k * size:(k + 1) * size])))
    return x.tobytes() if tone else pcm


def without_morse(pcm):
    """The same audio with Morse code silenced, and what it said. The speech model takes the beeps for speech and then
    repeats the names it was told to expect."""
    x = array.array("h", pcm[:len(pcm) // 2 * 2])
    found = morse.find(x)
    for _, a, b, _ in found:  # the bit of hiss before and after goes with it
        a, b = a if a > 4800 else 0, b if len(x) - b > 4800 else len(x)
        x[a:b] = array.array("h", bytes(2 * (b - a)))
    return x.tobytes() if found else pcm, ", ".join(m[0] for m in found)


def look_for_morse():
    """Read the Morse code in recordings of analog and AM channels, newest first. Older ones, from before this existed, get their turn too."""
    while True:
        keyed.clear()
        while r := next(iter(q("SELECT id,uid,wav,ms FROM calls WHERE kind='analog' AND wav IS NOT NULL AND morse IS NULL ORDER BY id DESC LIMIT 1")), None):
            text, begun = "", time.time()
            try:
                path = rec_path(r["wav"]) if (r["ms"] or 0) < 3600000 else None  # airport weather goes on for days
                pcm = plain_audio(path)[:8000 * 2 * 600] if path else b""
                rest, text = without_morse(pcm)
                # Words that were made up from the beeps, before this kept them away from the speech model
                if text and not has_voice(without_tones(rest)):
                    q("UPDATE texts SET text='',words='[]' WHERE call_id=? AND text!=''", r["id"])
            except Exception as e:  # one odd file must not end the search
                log("morse:", repr(e))
            q("UPDATE calls SET morse=? WHERE id=?", text, r["id"])
            if text:
                live.send({"t": "calls"})
            time.sleep(min(5, .05 + 2 * (time.time() - begun)))  # leaves the computer to the decoders most of the time
        keyed.wait(60)


def lead(pcm):
    """Bytes of dead space at the front, left where paging tones were silenced. The model stumbles over it.
    A fifth of a second stays, so the first word is not clipped."""
    start = next((i for i in range(0, len(pcm), 512) if any(pcm[i:i + 512])), 0)
    return max(0, start - 3200)


QUIET = 120  # loudness of 32768, about -49 dB: below this there is nothing to make out
SURE = .4    # the model's own average confidence in its words, below this they are guesses


def has_voice(pcm):
    """Whether someone's voice is in there, however briefly. A quick "copy" counts. A kerchunk, hiss, a squelch crash
    or a click does not, whatever its length.

    Vowels repeat at the pitch of the voice, 70 to 400 times a second, and drift only slowly. This wants about a tenth
    of a second of that, loud enough to hear, and stops looking as soon as it has it.
    """
    x = array.array("h", pcm[:len(pcm) // 2 * 2])
    mul, run, found, before = operator.mul, 0, 0, 0
    for start in range(0, len(x) - 255, 128):
        f = x[start:start + 256]
        mean = sum(f) / 256
        f = [v - mean for v in f]
        total, lag = sum(map(mul, f, f)), 0
        if total > 256 * QUIET ** 2:
            squares = [v * v for v in f]
            head, tail, best, dipped = total, total, .4, False
            for k in range(1, 115):
                head -= squares[256 - k]
                tail -= squares[k - 1]
                if not head or not tail:
                    break
                r = sum(map(mul, f, f[k:])) / math.sqrt(head * tail)
                dipped = dipped or r < .25  # the first, trivial likeness to itself has worn off
                if dipped and k >= 20 and r > best:
                    best, lag = r, k
            if lag:  # one pure tone is a beep, not a voice
                both = [p + r for p, r in zip(f, f[2:])]
                mid = f[1:-1]
                power = sum(map(mul, mid, mid))
                a = sum(map(mul, both, mid)) / power
                if sum((p - a * r) ** 2 for p, r in zip(both, mid)) < .01 * power:
                    lag = 0
        run = run + 1 if lag and before and abs(lag - before) <= max(3, before * .15) else 1 if lag else 0
        before = lag
        if run >= 3:
            found += 3 if run == 3 else 1
            if found >= 6:
                return True
    return False


def confident(words):
    return words if words and sum(w[2] for w in words) / len(words) >= SURE else []


def listen(program, model, pcm, prompt):
    ms = len(pcm) // 16
    x = array.array("h", pcm[:len(pcm) // 2 * 2])
    up = array.array("h", bytes(len(x) * 4))  # 8 to 16 kHz
    up[::2] = x
    up[1::2] = array.array("h", ((a + b) >> 1 for a, b in zip(x, x[1:] + x[-1:])))
    with tempfile.TemporaryDirectory(dir="/dev/shm" if os.access("/dev/shm", os.W_OK) else DATA) as d:  # in memory where there is one
        with wave.open(d + "/a.wav", "wb") as f:
            f.setnchannels(1)
            f.setsampwidth(2)
            f.setframerate(16000)
            f.writeframes(up.tobytes())
        # The model normally looks at 30 seconds whatever the length. Shorter calls are given less to look at, which saves most of the time.
        context = 0 if ms > 25000 else max(400, ms * 50 // 1000 + 150)
        name = MODELS[settings["speech_model"]]
        p = subprocess.Popen(["nice", "-n", "15", program, "-m", model, "-f", d + "/a.wav", "-l", "en", "-t", str(THREADS or max(1, min(3, (os.cpu_count() or 2) - 1))),
                            "-ac", str(context), "-dtw", name, "-nfa", "-sns", "-ojf", "-of", d + "/out", "-np", "--prompt", prompt],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        running.append(p)
        try:
            if offload.takes_over():  # a helper arrived while this one was getting started
                p.kill()
            err = p.communicate(timeout=1800)[1]
        finally:
            running.remove(p)
            if p.poll() is None:
                p.kill()
                p.communicate()
        if p.returncode:
            if offload.takes_over():
                raise Handed()
            raise Bad("The speech engine stopped: " + (err.decode("utf-8", "replace").strip().splitlines() or ["no reason given"])[-1][:200])
        return read_words(json.loads(open(d + "/out.json", "rb").read().decode("utf-8", "replace")))


class Handed(Exception):
    """A helper took over, so this computer stopped part way."""


def hand_over():
    """Stop writing here: the helper does it from the start, much sooner than this computer would finish."""
    if offload.takes_over():
        for p in list(running):
            p.kill()


def waiting():
    """The next recording to do, newest first, leaving out what a helper has in hand."""
    now = time.time()
    for k in [k for k, at in claimed.items() if now - at > 600]:
        del claimed[k]
    skip = list(claimed)
    return next(iter(q(f"""SELECT c.id,c.uid,c.start,c.wav,c.ms,c.kind,c.chan,c.src,c.tgt,c.to_radio,c.enc FROM texts t JOIN calls c ON c.id=t.call_id
                           WHERE t.text IS NULL AND NOT {"c.enc" if ring.locked else "0"} AND c.id NOT IN ({",".join("?" * len(skip)) or "0"}) ORDER BY t.back, t.at DESC, c.id DESC LIMIT 1""", *skip)), None)


def finished(r, words, took, heard, seconds):
    """Keep what was heard and tell whoever is waiting for it."""
    if heard and seconds:
        timed(took, seconds)
    recent.append({"id": r["id"], "took": round(took, 1), "after": round(time.time() - r["start"] - (r["ms"] or 0) / 1000), "words": len(words)})
    if r["enc"] and ring.locked:
        return  # locked meanwhile: it waits, and is done again after the unlock
    q("UPDATE texts SET text=?,words=?,at=? WHERE call_id=?", hide(" ".join(w[0] for w in words), r["enc"]), hide(json.dumps(words), r["enc"]), int(time.time()), r["id"])
    alerts.check_call(r["uid"])
    live.send({"t": "calls"})


def make(program, model, pcm, prompt):
    """The words in one recording, and whether there was a voice to look for at all."""
    clean = without_tones(pcm)
    heard = has_voice(clean)
    if not heard:
        return [], heard
    cut = lead(clean)
    words = confident(listen(program, model, clean[cut:], prompt))
    for w in words:
        w[1] += cut // 16  # times count from the start of the recording, not of what was listened to
    return words, heard


# ---------------------------------------------------------------- for a helper on another computer
def job():
    """Hand the next recording over, as audio and the names to expect."""
    while r := waiting():
        path = rec_path(r["wav"])
        pcm = plain_audio(path)[:8000 * 2 * 600] if path else b""
        if not pcm:
            finished(r, [], 0, False, 0)
            continue
        if r["kind"] == "analog":
            pcm = without_morse(pcm)[0]
        claimed[r["id"]] = time.time()
        state.update(step="helper", error="")
        current.update(id=r["id"], began=time.time())
        live.send({"t": "speech"})
        return {"id": r["id"], "prompt": hint(r), "audio": base64.b64encode(pcm).decode()}
    return None


def done(b):
    """What the helper made of it. Only for a recording it was handed, and only words of the expected shape."""
    call_id = b.get("id")
    if not isinstance(call_id, int) or claimed.pop(call_id, None) is None:
        return
    current.clear()
    r = next(iter(q("SELECT id,uid,start,ms,enc FROM calls WHERE id=?", call_id)), None)
    if not r:
        return
    if b.get("error"):
        log("transcript helper:", str(b["error"])[:200])
        failed[call_id] += 1
        if failed[call_id] >= 3:  # one odd file must not come back for ever
            finished(r, [], 0, False, 0)
        return
    words = []
    for w in b.get("words") if isinstance(b.get("words"), list) else []:
        if len(words) < 2000 and isinstance(w, list) and len(w) == 3 and isinstance(w[0], str) and all(isinstance(v, (int, float)) and 0 <= v < 1e7 for v in w[1:]):
            words.append([w[0][:80], int(w[1]), round(float(w[2]), 2)])
    took = b.get("took")
    finished(r, words, float(took) if isinstance(took, (int, float)) and 0 <= took < 1e5 else 0, bool(b.get("heard")), (r["ms"] or 0) / 1000)


def loop():
    global retry_at
    while True:
        wake.wait(5)
        wake.clear()
        q("DELETE FROM texts WHERE text IS NULL AND NOT back AND at<?", int(time.time()) - GIVE_UP)
        while True:
            if offload.takes_over():
                state.update(step="helper", error="", count=None)
                break
            if state["step"] == "helper":
                state["step"] = "off"
            r = waiting()
            rows = [r] if r else []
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
                    time_it(program, model)
                    break
                path, begun = rec_path(r["wav"]), time.time()
                current.update(id=r["id"], began=begun)
                live.send({"t": "speech"})
                pcm = plain_audio(path) if path else b""
                if r["kind"] == "analog":
                    pcm = without_morse(pcm)[0]
                words, heard = make(program, model, pcm, hint(r))
                finished(r, words, time.time() - begun, heard, len(pcm) / 16000)
            except Handed:
                state.update(step="helper", error="")
                break
            except Exception as e:  # a full disk, no internet or one odd file must not end the thread
                log("speech:", repr(e))
                state.update(step="error", count=None, error=str(e) if isinstance(e, Bad) else "The download failed. Check this computer's internet connection." if isinstance(e, OSError) else "Something went wrong. It tries again in a few minutes.")
                live.send({"t": "speech"})
                retry_at = time.time() + 300
                break
            finally:
                if current.get("id") not in claimed:  # the helper may have it by now
                    current.clear()


def again():
    """The settings changed: look right away, even after an error."""
    global retry_at
    retry_at, state["step"] = 0, "off" if state["step"] in ("error", "ready") else state["step"]
    wake.set()
