"""Noise cleanup: a second copy of an analog recording with the hiss turned down, made on this computer.

The program (native/clean, with the DeepFilterNet3 model inside) is downloaded once, when someone first ticks a channel,
and checked against noise.json. The original recording is never touched. Transcripts, tones and Morse code use the original:
in tests on noisy AM the speech model made as many mistakes with the cleaned copy.
"""
import os, shutil, subprocess, threading, time, wave

import transcribe
from core import Bad, P, REC, clean_path, live, log, plain_audio, q, read_json, rec_path, settings

LIST = os.path.join(os.path.dirname(os.path.abspath(__file__)), "noise.json")
HOME = os.environ.get("CONVWATCH_NOISE", P("noise"))
LIMIT = 18    # dB. At full strength the filter erases weak voices together with the noise.
BACK = 86400  # what came in up to a day before the channel was ticked is cleaned too
LONGEST = 900000  # ms. Airport weather goes on for days.
HEAR = ("analog", "am", "p25a", "dmra")  # digital voice has no hiss to take away
wake = threading.Event()
state = {"step": "off", "error": "", "count": None, "rate": None, "speed": None}  # speed: seconds of work for a second of audio
retry_at = 0


def chans():
    return [c["id"] for c in settings["channels"] if c["mode"] in HEAR and (settings["watch"].get(str(c["id"])) or {}).get("clean")]


def waiting(what="id,wav,ms", more="ORDER BY id DESC LIMIT 1"):
    ids = ",".join(map(str, chans())) or "0"
    return q(f"SELECT {what} FROM calls WHERE clean IS NULL AND kind='analog' AND wav IS NOT NULL AND ms<{LONGEST} AND chan IN ({ids}) AND start>? {more}", int(time.time()) - BACK)


def info():
    w = waiting("COUNT(*) AS n,COALESCE(SUM(ms),0) AS ms", "")[0]
    return {**state, "waiting": w["n"], "left": round(w["ms"] / 1000 * state["speed"]) if state["speed"] else None}


def ready():
    """The program, downloaded if it is missing."""
    d, arch = read_json(LIST, {}), os.uname().machine
    item = d.get("files", {}).get(arch)
    if not item:
        raise Bad(f"Noise cleanup is not available for this type of computer ({arch}).")
    tools = os.path.join(HOME, item["sha256"][:12])
    program = os.path.join(tools, "noise", "cwclean")
    if not os.path.exists(program):
        os.makedirs(HOME, exist_ok=True)
        if shutil.disk_usage(HOME).free < 5e8:
            raise Bad("There is not enough free space for the noise filter.")
        pack = os.path.join(HOME, "tools.tar.xz")
        transcribe.fetch(item, d["url"], pack, state)
        os.makedirs(tools, exist_ok=True)
        subprocess.run(["tar", "-xJf", pack, "-C", tools], check=True, capture_output=True)
        os.remove(pack)
        for x in os.listdir(HOME):  # the one before
            if x != item["sha256"][:12]:
                shutil.rmtree(os.path.join(HOME, x), ignore_errors=True)
    return program


def make(program, pcm):
    """The filter needs a moment to learn the noise, so it hears the first second twice. That part is thrown away again."""
    first = pcm[:16000]
    out = subprocess.run(["nice", "-n", "19", program, str(LIMIT)], input=first + pcm, capture_output=True, timeout=7200)
    if out.returncode or len(out.stdout) != len(first + pcm):
        raise RuntimeError("the noise filter stopped: " + out.stderr.decode(errors="replace")[-300:])
    return out.stdout[len(first):]


def save(name, pcm):
    path = clean_path(name)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with wave.open(path + ".part", "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(8000)
        f.writeframes(pcm)
    os.replace(path + ".part", path)
    if not rec_path(name):  # deleted meanwhile
        os.remove(path)


def one(r, program):
    path, begun, good = rec_path(r["wav"]), time.time(), 0
    try:
        pcm = plain_audio(path) if path else b""
        if pcm:
            save(r["wav"], make(program, pcm))
            good, took = 1, (time.time() - begun) / (len(pcm) / 16000)
            state["speed"] = round(took if state["speed"] is None else .8 * state["speed"] + .2 * took, 3)
    except (RuntimeError, subprocess.TimeoutExpired) as e:  # one odd recording must not hold up the rest
        log("noise:", repr(e)[:300])
    q("UPDATE calls SET clean=? WHERE id=?", good, r["id"])
    if good:
        live.send({"t": "calls"})


def loop():
    global retry_at
    while True:
        wake.wait(20)
        wake.clear()
        sweep()
        try:
            if not chans():
                state.update(step="off", error="", count=None)
                continue
            if time.time() < retry_at:
                continue
            program = ready()
            state.update(step="ready", error="", count=None)
            while r := next(iter(waiting()), None):
                state["step"] = "work"
                one(r, program)
            state["step"] = "ready"
        except Exception as e:  # no internet or a full disk must not end the thread
            log("noise:", repr(e))
            state.update(step="error", count=None, error=str(e) if isinstance(e, Bad) else "The download failed. Check this computer's internet connection." if isinstance(e, OSError) else "Something went wrong. It tries again in a few minutes.")
            retry_at = time.time() + 300


def again():
    """The settings changed: look right away, even after an error."""
    global retry_at
    retry_at = 0
    wake.set()


swept = 0


def sweep():
    """A cleaned copy goes when its recording goes, whatever removed that. Usually core.drop_clean has done it already."""
    global swept
    if time.time() < swept + 3600:
        return
    swept = time.time()
    top = clean_path("")
    for d, _, files in os.walk(top):
        for f in files:
            path = os.path.join(d, f)
            if not os.path.exists(os.path.join(REC, os.path.relpath(path, top))) and os.stat(path).st_mtime < time.time() - 60:
                os.remove(path)
