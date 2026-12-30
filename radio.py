"""Runs the receivers. Each channel has its own DSD-neo. A dongle with one channel is opened by DSD-neo directly; a dongle
with several is opened by cwtuner, which hands each decoder its own channel and hops only when they do not fit together.
A channel that is both digital and analog has two decoders, and a Splitter that gives each one its own share of the signal.
"""
import array, collections, json, os, re, secrets, select, socket, subprocess, threading, time

import alerts, hardware, mmdvm, noise, pager, signaling, transcribe
from core import DATA, MIXED, P, REC, Bad, audio, db, have_key, keys, live, lock, log, ring, settings, write_private

HERE = os.path.dirname(os.path.abspath(__file__))
DSD = os.environ.get("CONVWATCH_DSD", "/opt/dsd-neo/bin/dsd-neo")
TUNER = os.environ.get("CONVWATCH_TUNER", "/opt/convwatch/bin/cwtuner")
TONES = os.environ.get("CONVWATCH_TONES", "/opt/convwatch/bin/cwtones")
EEPROM = os.environ.get("CONVWATCH_EEPROM", "/opt/dsd-neo/bin/rtl_eeprom")
API_PORT, AUDIO_PORT, TUNER_PORT, MODEM_PORT = 9911, 23456, 7400, 7355  # each channel adds its slot number

# ---------------------------------------------------------------- planning
RATES = (960000, 1920000, 2400000)
EDGE = 0.4         # the part of the sampled band each side of center that is clean enough to use
CENTER_GAP = 30000  # a dongle has a false signal at its exact center
LOOK_MS = 50       # retune, settle and measure, per stop


def tune(freqs, rate):
    """A center frequency that fits these channels without putting one on the center spike, or None."""
    mid = (freqs[0] + freqs[-1]) // 2
    for k in range(0, 400):
        for c in (mid + k * 2500, mid - k * 2500):
            if max(abs(f - c) for f in freqs) + 8000 <= rate * EDGE and min(abs(f - c) for f in freqs) >= CENTER_GAP:
                return c
    return None


def plan(channels):
    """Group channels into as few tunings as possible. Channels: enabled ones on a single RTL-SDR."""
    todo = sorted(channels, key=lambda c: c["frequency_mhz"])
    groups = []
    for c in todo:
        f = round(c["frequency_mhz"] * 1e6)
        if groups and tune(groups[-1][0] + [f], RATES[-1]):
            groups[-1][0].append(f)
            groups[-1][1].append(c)
        else:
            groups.append(([f], [c]))
    rate = next(r for r in RATES if all(tune(g[0], r) for g in groups)) if groups else RATES[0]
    return {"rate": rate, "stops": [{"center": tune(f, rate), "channels": cs} for f, cs in groups]}


def lap_ms(n, priority):
    return LOOK_MS * (2 * (n - 1) if priority and n > 2 else n)


def describe(channels, receivers):
    """What this set of channels means for the listener, receiver by receiver."""
    out = []
    for r in receivers:
        cs = [c for c in channels if c["enabled"] and c["receiver"] == r["id"]]
        if r["source"] == "mmdvm" or not cs:
            out.append({"receiver": r["id"], "stops": [[c["id"] for c in cs]] if cs else [], "hops": False})
            continue
        p = plan(cs)
        stops = [[c["id"] for c in s["channels"]] for s in p["stops"]]
        fs = [c["frequency_mhz"] for c in cs]
        out.append({"receiver": r["id"], "stops": stops, "hops": len(stops) > 1, "span_mhz": round(max(fs) - min(fs), 4),
                    "lap_ms": lap_ms(len(stops), any(c["priority"] for c in cs)) if len(stops) > 1 else 0})
    return out


def hop_mark(channels, receivers):
    """Changes whenever the operator should look at the drawbacks again."""
    freq = {c["id"]: c["frequency_mhz"] for c in channels}
    return ";".join("|".join(",".join(str(freq[i]) for i in s) for s in d["stops"]) for d in describe(channels, receivers) if d["hops"])


def check(channels, receivers, accept):
    ids = {r["id"]: r for r in receivers}
    for c in channels:
        r = ids.get(c["receiver"])
        if not r:
            raise Bad(f"{c['name']} has no receiver. Choose one.")
        if r["source"] == "mmdvm" and c["mode"] != "p25":
            raise Bad("An MMDVM board only works for P25 here. Use an RTL-SDR for DMR, analog or AM.")
    boards = [r for r in receivers if r["source"] == "mmdvm"]
    if len(boards) > 1:
        raise Bad("Only one MMDVM board is supported.")
    if boards and sum(c["enabled"] and c["receiver"] == boards[0]["id"] for c in channels) > 1:
        raise Bad("An MMDVM board receives one channel only. Put the other channels on an RTL-SDR.")
    rtl = [r["device"] for r in receivers if r["source"] == "rtl"]
    if len(set(rtl)) != len(rtl):
        raise Bad("Two receivers point at the same dongle. Give each its own number or serial.")
    mark = hop_mark(channels, receivers)
    if mark and mark != settings["scan_ok"] and not accept:
        raise Bad("These channels are too far apart to hear at once. Accept the scanning drawbacks to save, or turn a channel off.")
    return mark


# ---------------------------------------------------------------- live state
status = {}     # channel id -> what it is doing
tuners = {}     # receiver id -> the scanner's last report
alarms = []     # newest first
modem_state = {"ok": None, "text": ""}
BLANK = {"decoder": "starting", "message": "", "calls": [], "snr": None, "cfo": None, "voice_errs": None}


def changed():
    live.send({"t": "state"})


def raise_alarm(chan, src, tgt, at, voice, kind="radio"):
    with lock:
        alarms[:] = [{"chan": chan, "src": src, "tgt": tgt, "at": at, "voice": voice, "type": kind}] + \
                    [a for a in alarms if (a["chan"], a["src"]) != (chan, src)][:7]
    alerts.emergency(chan, src, tgt, at, voice, kind)
    changed()


def trouble(i):
    """Why a channel is not being heard, or nothing."""
    s, c = status.get(i) or {}, running.get(i)
    if held() or not c:
        return ""
    if c.r["source"] == "mmdvm" and modem_state["ok"] is False:
        return modem_state["text"]
    return (tuners.get(c.r["id"]) or {}).get("error") or (s.get("message") if s.get("decoder") == "error" else "")


def on_modem(ok, text):
    modem_state.update(ok=ok, text=text)
    for c in list(running.values()):
        if c.r["source"] == "mmdvm":
            c.note(text)
    changed()


# ---------------------------------------------------------------- one channel
# A frame that passed its checks: the NAC of P25 or the color code of DMR was read. Voice and noise do not get that far.
DIGITAL = re.compile(r"Sync: +[+-]?(P25p1 +NAC/CC: [0-9A-F]{3};|DMR .*Color Code=\d\d)")


def tone_text(row):
    v = row.get("receive_value") or 0
    if not row.get("receive_known"):
        return ""
    return {4: f"CTCSS {v / 10:.1f}", 5: f"DCS D{v >> 1:03o}{'NI'[v & 1]}"}.get(row.get("receive_kind"), "")


def call_kind(row):
    if row.get("analog_mode"):
        return "analog"
    text = row.get("event", "")
    for word, kind in (("Private", "private"), ("Group", "group"), ("Telephone", "phone"), ("Interconnect", "phone")):
        if word in text:
            return kind
    return {2: "voice", 3: "data", 4: "control"}.get(row.get("category"), "other")


class Channel:
    ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
    EXPLAIN = (
        (("usb_claim_interface", "resource busy"), "The RTL-SDR is in use by another program. Stop that program, or unplug and replug the dongle."),
        (("no supported devices", "no matching", "no rtl", "no device"), "No RTL-SDR found. Check that the dongle is plugged in."),
        (("permission", "access denied"), "No permission to open the RTL-SDR. Unplug and replug it, or restart the server."))

    tag, side = "", None  # the analog half of a mixed channel has a tag for its file names, and its other half has it as side

    def __init__(self, c, r, slot, tuned, free=None):
        self.c, self.r, self.id, self.slot, self.tuned = c, r, c["id"], slot, tuned
        self.slots = {slot}  # every number whose ports are taken
        self.mode = MIXED.get(c["mode"], c["mode"])
        self.freq = round(c["frequency_mhz"] * 1e6)
        self.api_port, self.audio_port, self.iq_port = API_PORT + slot, AUDIO_PORT + 4 * slot, TUNER_PORT + slot
        self.tuner_port = self.iq_port
        first = self.id == 1  # the first channel keeps the file names from before there were several
        self.dir = REC if first else os.path.join(REC, str(self.id))
        self.prefix = "" if first else f"{self.id}/"
        name = f"journal-{self.id}{self.tag}" if self.tag or not first else "journal"
        self.journal, self.mark = P(name + ".jsonl"), P(name + ".offset")
        self.token = P(f"api-{self.id}{self.tag}.token")
        self.proc, self.tones, self.wake, self.stopping = None, None, threading.Event(), False
        self.log, self.nac, self.again = collections.deque(maxlen=400), None, False
        self.recent, self.starts, self.mdc, self.site = {}, {}, collections.deque(maxlen=50), 0
        self.errs = collections.deque(maxlen=600)  # (when, voice errors per frame)
        self.timeline = collections.deque([(0, [])], maxlen=400)  # (when, calls): decides what a limited listener may hear
        self.calls, self.digital = [], collections.deque(maxlen=400)  # what is on the air, and when digital frames were heard
        os.makedirs(self.dir, exist_ok=True)
        if not self.tag:
            status[self.id] = dict(BLANK)

    @property
    def catch(self):
        """Where the decoder writes recordings. With protected keys that is memory, so nothing it decrypted touches the disk."""
        if not ring.strict or self.mode in ("analog", "am"):
            return self.dir
        d = os.path.join(ring.shm, "audio", str(self.id))
        os.makedirs(d, exist_ok=True)
        return d

    def store(self, wav, enc):
        """Bring a finished recording from memory to the disk, sealed if the call was encrypted. Returns the name it can be played under."""
        name = os.path.basename(wav)
        caught, there = os.path.join(ring.shm, "audio", str(self.id), name), os.path.join(self.dir, name)
        if not os.path.isfile(caught):
            return wav if os.path.isfile(there) or not ring.strict else None, 0  # memory is empty after a power cut
        with open(caught, "rb") as f:
            data = f.read()
        if enc:
            if ring.strict and not ring.vault:  # locked while this one was on the air
                os.remove(caught)
                return None, 0
            data = ring.seal(data) if ring.strict else data
        with open(there + ".part", "wb") as f:
            f.write(data)
        os.replace(there + ".part", there)
        os.remove(caught)
        return wav, int(bool(enc and ring.strict))

    def set(self, **kw):
        s = status.get(self.id)
        if s is not None and any(s.get(k) != v for k, v in kw.items()):
            s.update(kw)
            changed()

    def note(self, line):
        if line:
            self.log.append(line[:300])

    def begin(self):
        self.socks = [self.listen(self.audio_port), self.listen(self.audio_port + 2)]
        self.threads = [threading.Thread(target=f, daemon=True) for f in
                        (self.run, self.api_loop, self.journal_loop, self.audio_loop)]
        for t in self.threads:
            t.start()

    @staticmethod
    def listen(port):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("127.0.0.1", port))
        return s

    def argv(self):
        s, r = self.c, self.r
        test = os.environ.get("CONVWATCH_TEST_IQ")
        if r["source"] == "mmdvm":
            source, test = f"tcp:127.0.0.1:{MODEM_PORT}", None
        elif self.tuned:
            source, test = f"iqtcp:127.0.0.1:{self.iq_port}:48000:cs16:{self.freq}", None
        else:
            source = f"rtl:{r['device']}:{s['frequency_mhz']:.6f}M:{r['gain']}:{r['ppm']}:48:0:1{':bias=on' if r['bias_tee'] else ''}"
        a = [DSD] + (["--iq-replay", test, "--iq-replay-rate", "realtime"] if test else ["-i", source])
        if r["source"] == "rtl" and r["auto_ppm"] and not self.tuned and self.mode != "am":  # aircraft carriers are offset on purpose
            a.append("--auto-ppm")
        # Locked C4FM matters: with automatic modulation DSD-neo often misses the header that
        # starts a call after idle time, which mutes the start of an encrypted call.
        a.append({"p25": "-f1", "dmr": "-fs", "both": "-ft", "analog": "-fA", "am": "-fM"}[self.mode])
        if self.mode in ("p25", "both"):
            a += {"c4fm": ["-mc"], "cqpsk": ["-mq"], "auto": []}[s["modulation"]]
            if s["nac"]:
                a += ["--nac-allow", s["nac"].zfill(3)]
        elif self.mode == "dmr":
            a.append("-mc")
        if self.mode in ("dmr", "both"):
            if s["color_code"]:
                a += ["--dcc-allow", s["color_code"]]
            if s["slot"] != "both":
                a += ["--slot-allow", s["slot"]]
            if s["bp_key"]:
                a += ["-b", s["bp_key"]]
        if self.mode in ("analog", "am"):
            am, wide = self.mode == "am", s["analog_width"] == "wide"
            a += ["--squelch", str(s["squelch_level"]) if s["squelch"] == "level" else s["squelch"] + (f"+{s['squelch_margin']}" if s["squelch_margin"] else ""),
                  *(("--am-bandwidth-hz", "10000" if wide else "6000") if am else ("--nfm-bandwidth-hz", "16000" if wide else "11000")),
                  "--analog-record-max-gap-ms", "1000"]
            if s["tone"] and not am:
                a += ["--tone-allow", s["tone"]]
        a += ["-o", f"udp:127.0.0.1:{self.audio_port}", "-P", "-7", self.catch, "--wav-journal", self.journal,
              "--api", str(self.api_port), "--api-token-file", self.token]
        if any(v["key"] for v in keys.values()) and self.mode not in ("analog", "am"):
            a += ["-K", ring.csv]
        return a

    def restart(self):  # only for new keys, so the analog half carries on
        self.again = True
        self.wake.set()
        p = self.proc
        if p and p.poll() is None:
            p.terminate()

    def run(self):
        delay = 3
        while not self.stopping:
            self.wake.clear()
            self.again = False
            write_private(self.token, secrets.token_hex(24) + "\n")
            self.log.clear()
            started = time.time()
            self.set(**{**BLANK, "calls": []})
            try:
                with lock:
                    argv = self.argv()
                self.proc = subprocess.Popen(argv, cwd=DATA, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                             stderr=subprocess.STDOUT)
            except OSError as e:
                self.set(decoder="error", message=f"Cannot start the decoder: {e}")
                self.wake.wait(30)
                continue
            for raw in self.proc.stdout:
                line = self.ANSI.sub("", raw.decode("utf-8", "replace")).strip()
                if m := re.search(r"NAC/CC: ([0-9A-F]{3});", line):
                    self.nac = int(m[1], 16)
                if self.side and DIGITAL.search(line):
                    self.digital.append(time.time())
                try:
                    if self.on_line(line):
                        continue
                except Exception as e:  # one odd message must never stop the decoder
                    log("signaling:", type(e).__name__, line.split(" ")[0])  # never the message, it may hold a key
                self.note(line)
            code = self.proc.wait()
            if self.stopping:
                return
            if self.again:
                delay = 3
                continue
            text = "\n".join(self.log).lower()
            why = next((t for words, t in self.EXPLAIN if any(w in text for w in words)),
                       f"The decoder stopped (exit code {code}). See Logs under Settings.")
            t = tuners.get(self.r["id"], {})
            self.set(decoder="error", message=t.get("error") or why if self.tuned else why, calls=[])
            delay = 3 if self.tuned or time.time() - started > 60 else min(delay * 2, 60)
            self.wake.wait(delay)

    def stop(self):
        self.stopping = True
        self.wake.set()
        for p in (self.proc, self.tones):
            if p and p.poll() is None:
                p.terminate()

    def finish(self):
        for p in (self.proc, self.tones):
            if p:
                try:
                    p.wait(8)
                except subprocess.TimeoutExpired:
                    p.kill()
        for t in self.threads:
            t.join(8)
        for s in self.socks:
            s.close()

    # ---- signaling
    def on_line(self, line):
        """Returns whether the line was only meant for us."""
        ours = line.startswith("CW-")
        m = signaling.decode(line, conventional=time.time() > self.site)
        if m:
            if m["sig"] == "trunked" and m["kind"] == "TSBK":
                self.site = time.time() + 60
            self.log_frame(m)
        return ours

    def wanted(self, m):
        return m["kind"] == "CSBK" or not self.c["nac"] or self.nac == int(self.c["nac"], 16)

    def log_frame(self, m):
        now = time.time()
        with lock:
            self.settle(now)
            old = self.recent.get(m["key"])
            if old:  # radios send most things several times
                old["seen"], old["times"] = now, old["times"] + 1
                if now - old["saved"] > 1:
                    self.flush(old)
                return
            if len(self.recent) > 300:
                return  # noise or a trunked control channel; do not let it flood the disk
            row = db.execute("""INSERT INTO frames(at,last,chan,kind,op,mfid,nac,crc,src,tgt,to_radio,sig,title,raw,slot)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                             (now, now, self.id, m["kind"], m["op"], m["mfid"], m.get("nac", self.nac), int(m["crc"]), m["src"], m["tgt"],
                              int(m["to_radio"]), m["sig"], m["title"], m["raw"], m.get("slot"))).lastrowid
            r = self.recent[m["key"]] = {"seen": now, "saved": now, "times": 1, "frame": row, "call": None}
            if m["sig"] in signaling.CALL_LOG and self.wanted(m):
                r["call"] = self.log_signal(m, now, "DMR" if m["kind"] == "CSBK" else "P25")
        live.send({"t": "calls"})

    def settle(self, now):
        """Write down repeats that came in since the row was last saved, and forget messages that stopped."""
        for k, r in list(self.recent.items()):
            if r["seen"] > r["saved"] and now - r["seen"] > 1:
                self.flush(r)
            if now - r["seen"] > 30:
                del self.recent[k]

    def flush(self, r):
        r["saved"] = time.time()
        db.execute("UPDATE frames SET times=?,last=? WHERE id=?", (r["times"], r["seen"], r["frame"]))
        if r["call"]:
            db.execute("UPDATE calls SET times=?,end=? WHERE id=?", (r["times"], int(r["seen"]), r["call"]))
            live.send({"t": "calls"})

    def log_signal(self, m, now, proto="P25"):
        alarm = m["sig"] == "emergency"
        row = db.execute("""INSERT INTO calls(uid,start,end,src,tgt,kind,to_radio,sig,status,emergency,nac,freq,detail,proto,chan,tone,slot)
            VALUES(?,?,?,?,?,'signal',?,?,?,?,?,?,?,?,?,?,?)""",
                         (f"sig-{secrets.token_hex(8)}", int(now), int(now), m["src"], m["tgt"], int(m["to_radio"]), m["sig"], m["status"],
                          int(alarm), self.nac if proto == "P25" else None, self.freq, m["title"], proto, self.id, m.get("tone"), m.get("slot")))
        if m["sig"] in ("monitor", "disable", "enable") or m["title"] in ("Radio inhibit", "Radio enable"):
            alerts.command(self.id, m["sig"], m["title"], m["src"], m["tgt"], int(now), proto)
        if alarm:
            raise_alarm(self.id, m["src"], m["tgt"], int(now), False, "mdc" if proto == "Analog" else "radio")
        return row.lastrowid

    def link_requests(self, src, start, call):
        """Tie a talk permit request to the call it led to. 'start' is exact when we saw the call begin, else a whole second."""
        exact = next((t for t in reversed(self.starts.get(src, ())) if abs(t - start) < 2), None)
        lo, hi = (exact, exact) if exact else (start, start + 1)
        db.execute(f"""UPDATE frames SET call_id=? WHERE call_id IS NULL AND chan=? AND src=? AND at BETWEEN ? AND ?
            AND sig IN ({','.join('?' * len(signaling.LINKED))})""",
                   (call, self.id, src, lo - signaling.LINK_SECONDS, hi, *signaling.LINKED))

    def on_position(self, m):
        """One position report. A long call or a data channel sends many, and the call's own row shows only the newest."""
        if m.get("source_id") and m.get("lat") is not None and m.get("lon") is not None:
            db.execute("INSERT INTO places(at,chan,src,lat,lon) VALUES(?,?,?,?,?)", (int(time.time()), self.id, m["source_id"], m["lat"], m["lon"]))

    def link_places(self, uid, src, start, end, pos):
        """Tie positions to the call they were sent in, which also decides who may see them."""
        call = db.execute("SELECT id FROM calls WHERE uid=?", (uid,)).fetchone()["id"]
        db.execute("UPDATE places SET call_id=? WHERE call_id IS NULL AND chan=? AND src=? AND at BETWEEN ? AND ?", (call, self.id, src, start - 2, end + 5))
        if pos and not db.execute("SELECT 1 FROM places WHERE call_id=? AND ABS(lat-?)<1e-6 AND ABS(lon-?)<1e-6", (call, pos["lat"], pos["lon"])).fetchone():
            db.execute("INSERT INTO places(at,chan,src,lat,lon,call_id) VALUES(?,?,?,?,?,?)", (end, self.id, src, pos["lat"], pos["lon"], call))

    # ---- decoder events
    def on_event(self, row):
        analog = bool(row.get("analog_mode"))
        if row.get("category") not in (2, 3, 4) or \
                not (analog or row.get("source_id") or row.get("target_id") or row.get("text")):
            return
        # The recording journal names the ring as 16 hex digits, the API as decimal.
        uid = f"{int(row['ring']):016X}-{row['slot']}-{row['push']}"
        enc = 1 if row.get("enc") else 0
        end = row.get("event_time") or int(time.time())
        start = row.get("event_start_time") or end
        pos = row.get("pos") or {}
        detail = " ".join(x for x in (row.get("text"), None if pos else row.get("gps")) if x)
        code = {row.get("access_code_kind"): row.get("access_code")}  # 1 is a DMR color code, 2 a P25 NAC
        dmr = row.get("access_code_kind") == 1 or " DMR " in row.get("event", "")
        src, tgt, kind = row.get("source_id") or 0, row.get("target_id") or 0, call_kind(row)
        if row["category"] != 2 and not detail and not pos:
            # Signaling the decoder could not turn into anything useful. P25 is already logged from its raw bytes.
            if dmr:
                text = re.sub(r"^\S+ \S+ ", "", row.get("event", "")).strip()
                self.log_frame({**signaling.message("data", text[:200], src, tgt, kind == "private"), "kind": "DMR", "op": None,
                                "mfid": None, "crc": True, "raw": "", "key": text, "nac": None})
            return
        if analog:
            src, extra = self.mdc_ids(start, end)
            detail = " ".join(x for x in (detail, extra) if x)
        heard = [v for t, v in list(self.errs) if start - 1 <= t <= end + 1.5] if row["category"] == 2 and not analog else []
        with lock:
            db.execute(
                """INSERT INTO calls(uid,start,end,src,tgt,kind,emergency,enc,alg,kid,nac,freq,talker,detail,proto,slot,cc,tone,to_radio,lat,lon,chan,errs)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(uid) DO UPDATE SET start=excluded.start,end=excluded.end,
                src=excluded.src,tgt=excluded.tgt,kind=excluded.kind,emergency=excluded.emergency,enc=excluded.enc,
                alg=excluded.alg,kid=excluded.kid,nac=excluded.nac,freq=excluded.freq,talker=excluded.talker,
                detail=excluded.detail,proto=excluded.proto,slot=excluded.slot,cc=excluded.cc,tone=excluded.tone,
                to_radio=excluded.to_radio,
                lat=CASE WHEN excluded.lat IS NULL AND excluded.src=src THEN lat ELSE excluded.lat END,
                lon=CASE WHEN excluded.lat IS NULL AND excluded.src=src THEN lon ELSE excluded.lon END,errs=COALESCE(excluded.errs,errs)""",
                (uid, start, end, src, tgt, kind, 1 if row.get("emergency") else 0, enc, row.get("enc_alg") if enc else None,
                 row.get("enc_key") if enc else None, code.get(2), self.freq, row.get("alias") or "", detail[:500],
                 "Analog" if analog else "DMR" if dmr else "P25",
                 (row.get("receive_slot") or row["slot"] + 1) if dmr else None, code.get(1), tone_text(row) if analog else None,
                 int(kind == "private"), pos.get("lat"), pos.get("lon"), self.id, round(sum(heard) / len(heard), 2) if heard else None))
            if src and not analog:
                self.link_places(uid, src, start, end, pos)
            if row["category"] == 2 and src and not analog and not dmr:
                self.link_requests(src, start, db.execute("SELECT id FROM calls WHERE uid=?", (uid,)).fetchone()["id"])
        if row["category"] == 2:
            alerts.check_call(uid)
        if row.get("emergency"):
            raise_alarm(self.id, src, tgt, end, True)
        live.send({"t": "calls"})

    def playable(self, a):
        return not a["enc"] or have_key(a["algid"], a["kid"]) or \
            bool(self.c["bp_key"] and a["protocol_label"] == "DMR" and not a["algid"])

    def on_message(self, m):
        t = m.get("type")
        if t == "event":
            self.on_event(m["row"])
        elif t == "position":
            self.on_position(m)
        elif t == "call":
            now, calls = time.time(), []
            for a in m["slots"]:
                if a["state"] != 2:
                    continue
                analog = bool(a["analog_mode"])
                src = a["src_id"]
                if analog:
                    src = next((u for t_, u, _ in reversed(self.mdc) if t_ > now - a["elapsed_ms"] / 1000 - 1), 0)
                elif src:
                    begun, seen = now - a["elapsed_ms"] / 1000, self.starts.setdefault(src, collections.deque(maxlen=20))
                    if not seen or begun - seen[-1] > 1:
                        seen.append(begun)
                        if len(self.starts) > 500:
                            self.starts.pop(next(iter(self.starts)))
                calls.append({
                    "src": src, "tgt": a["tg_id"], "enc": a["enc"], "alg": a["algid"], "kid": a["kid"], "emergency": a["emergency"],
                    "ms": a["elapsed_ms"], "slot": a["slot"] + 1 if a["protocol_label"] == "DMR" else None,
                    "kind": "analog" if analog else "private" if a["kind"] == 3 else "group",
                    "tone": tone_text(a) if analog else "", "have_key": self.playable(a)})
            self.calls = calls
            self.on_air(now)
        elif t == "metrics":
            r = lambda v, n=1: None if v is None else round(v, n)
            self.set(snr=r(m.get("snr_db")), cfo=r(m.get("cfo_hz"), 0))
        elif t == "quality":
            v = m.get("p1_voice") or {}
            if v.get("valid"):
                self.errs.append((time.time(), v["errs_per_frame"]))
            self.set(voice_errs=round(v["errs_per_frame"], 2) if v.get("valid") else None)

    def on_air(self, now):
        """The calls going on right now, from both halves of a mixed channel."""
        calls = self.calls + (self.side.calls if self.side else [])
        if calls or self.timeline[-1][1]:
            self.timeline.append((now, calls))
        self.set(calls=calls)

    def api_loop(self):
        while not self.stopping:
            try:
                with socket.create_connection(("127.0.0.1", self.api_port), 3) as s:
                    s.settimeout(20)
                    f = s.makefile("rwb")
                    f.readline()
                    token = open(self.token).read().strip()
                    for c in ({"id": 1, "cmd": "auth", "params": {"token": token}},
                              {"id": 2, "cmd": "subscribe", "topics": ["call", "event", "metrics", "quality", "positions"]}):
                        f.write(json.dumps(c).encode() + b"\n")
                    f.flush()
                    for line in f:
                        m = json.loads(line)
                        if m.get("ok") is False:
                            raise OSError(m.get("error"))
                        if m.get("id") == 2:
                            self.set(decoder="running", message="")
                        self.on_message(m)
            except (OSError, ValueError, KeyError) as e:
                if not self.stopping and not isinstance(e, (ConnectionRefusedError, TimeoutError)):
                    log("decoder API:", repr(e))
            time.sleep(0.5)

    def journal_loop(self):
        """Tie finished recordings to call rows. The offset is kept so a restart never drops one."""
        try:
            offset = int(open(self.mark).read())
        except (FileNotFoundError, ValueError):
            offset = 0
        waiting, by_id, last = {}, {}, False  # recordings whose call row has not arrived yet; pending ids
        saved = offset
        while True:
            last = self.stopping and (self.proc is None or self.proc.poll() is not None)
            try:
                if os.path.getsize(self.journal) < offset:
                    offset = 0
                with open(self.journal, "rb") as f:
                    f.seek(offset)
                    for line in f:
                        if not line.endswith(b"\n"):
                            break
                        offset += len(line)
                        try:
                            r = json.loads(line)
                        except ValueError:
                            continue
                        if r.get("type") == "publish":
                            by_id[r["id"]] = r
                            if len(by_id) > 200:
                                by_id.pop(next(iter(by_id)))
                            if r.get("row"):
                                waiting[r["id"]] = (r, time.time())
                        elif r.get("type") == "link" and r.get("id") in by_id:
                            p = {**by_id[r["id"]], **{k: r[k] for k in ("instance", "slot", "row") if k in r}}
                            waiting[r["id"]] = (p, time.time())
            except FileNotFoundError:
                pass
            for i, (r, seen) in list(waiting.items()):
                uid = f"{r['instance']}-{r['slot']}-{r['row']}"
                wav = self.prefix + os.path.basename(r["file"])
                with lock:
                    row = db.execute("SELECT enc FROM calls WHERE uid=?", (uid,)).fetchone()
                    late = not row and time.time() - seen > 10
                    if row or late:  # nobody knows whether a late one was encrypted, so it is treated as if
                        try:
                            wav, sealed = self.store(wav, late or row["enc"])
                        except OSError as e:
                            log("recording:", repr(e))
                            if time.time() - seen < 600:  # a full disk: the cleanup makes room
                                continue
                            wav, sealed = None, 0
                    hit = row and db.execute("UPDATE calls SET wav=?, ms=?, sealed=? WHERE uid=?", (wav, r["duration_ms"], sealed, uid)).rowcount
                    if late:  # the event was missed: rebuild the row from the journal
                        num = lambda v: int(v) if str(v).isdigit() else 0
                        db.execute("INSERT OR IGNORE INTO calls(uid,start,end,src,tgt,kind,wav,ms,chan,sealed) VALUES(?,?,?,?,?,?,?,?,?,?)",
                                   (uid, r["start"], r["t"], num(r["source"]), num(r["target"]), "voice", wav, r["duration_ms"], self.id, sealed))
                        hit = 1
                if hit:
                    del waiting[i]
                    alerts.check_call(uid)
                    transcribe.recorded(uid)
                    noise.wake.set()
                    live.send({"t": "calls"})
            if not waiting and saved != offset:
                write_private(self.mark, str(offset))
                saved = offset
            with lock:
                self.settle(time.time() + (60 if last else 0))
            if last:
                return
            time.sleep(0.5)

    # ---- audio
    def audio_loop(self):
        """Turn whatever the decoder sends into one format for browsers: 8 kHz mono, one stream per timeslot."""
        heard, ear = 0, pager.Ear(self.on_p25_tones) if self.mode in ("p25", "both") else None
        if self.mode == "analog":
            try:
                self.tones = subprocess.Popen([TONES], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
                threading.Thread(target=self.tones_loop, daemon=True).start()
            except OSError as e:
                self.note(f"MDC and paging tones are off: {e}")
        while not self.stopping:
            ready = select.select(self.socks, [], [], 0.1)[0]
            now = time.time()
            if not ready and ear and heard and now - heard > .5:  # P25 voice comes in lumps, so a shorter gap is not its end
                heard = 0
                ear.quiet()
            elif not ready and not ear and heard and now - heard < 2:
                self.feed_tones(bytes(9600))  # a little silence after a call lets the last tone finish
            for sock in ready:
                data = sock.recv(65536)
                pcm = array.array("h", data[:len(data) // 2 * 2])
                if sock is self.socks[1]:  # analog: 48 kHz mono
                    heard = now
                    self.feed_tones(pcm.tobytes())
                    pcm = array.array("h", (sum(pcm[i:i + 6]) // 6 for i in range(0, len(pcm) - 5, 6)))
                elif ear and len(pcm) == 160:  # some departments page over P25 voice
                    heard = now
                    ear.feed(pcm)
                if self.mode in ("dmr", "both") and len(pcm) == 320:  # two slots side by side
                    one, two = pcm[::2], pcm[1::2]
                    if one == two:  # one call on both sides
                        audio.send((self.id, 0, now, one.tobytes()))
                    else:
                        audio.send((self.id, 1, now, one.tobytes()))
                        audio.send((self.id, 2, now, two.tobytes()))
                else:
                    audio.send((self.id, 0, now, pcm.tobytes()))

    def feed_tones(self, data):
        try:
            if self.tones:
                self.tones.stdin.write(data)
                self.tones.stdin.flush()
        except OSError:
            self.tones = None

    def tones_loop(self):
        for line in self.tones.stdout:
            try:
                self.on_tones(json.loads(line))
            except (ValueError, KeyError) as e:
                log("tones:", repr(e))

    def on_p25_tones(self, a, b):
        try:
            a, b = alerts.nearest(a, b)
            self.on_tones({"t": "qc2" if b else "tone", "a": a, "b": b, "proto": "P25"})
        except Exception as e:  # odd audio must never stop the sound
            log("tones:", repr(e))

    def on_tones(self, t):
        now, proto = time.time(), t.get("proto", "Analog")
        if t["t"] == "mdc":
            m = signaling.describe_mdc(t)
            if m["src"]:
                self.mdc.append((now, m["src"], m["sig"]))
            frame = {**m, "kind": "MDC", "op": t["op"], "mfid": None}
        else:
            a, b = t["a"], t.get("b", 0)
            title = f"Quick Call II, {a:.1f} then {b:.1f} Hz" if b else f"Long tone, {a:.1f} Hz"
            m = signaling.message("tones", title)
            m["tone"] = f"{a:.1f}/{b:.1f}" if b else f"{a:.1f}"
            frame = {**m, "kind": "Tones", "op": None, "mfid": None, "raw": m["tone"]}
        if m["sig"] == "tones":
            alerts.toned(self.id, m["tone"], now)
            transcribe.paged(self.id)
        with lock:
            # Every burst is its own event, unlike P25 blocks, so nothing is merged here.
            db.execute("INSERT INTO frames(at,last,chan,kind,op,src,tgt,to_radio,sig,title,raw) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (now, now, self.id, frame["kind"], frame["op"], m["src"], m["tgt"], int(m["to_radio"]), m["sig"], m["title"], frame["raw"]))
            if m["sig"] in signaling.CALL_LOG + ("tones",):
                self.log_signal(m, now, proto)
            elif m["sig"] == "ptt":  # the ID sent as the radio unkeys can arrive after the call was logged
                db.execute("UPDATE calls SET src=? WHERE id=(SELECT MAX(id) FROM calls WHERE chan=? AND kind='analog') "
                           "AND src=0 AND end>=?", (m["src"], self.id, int(now) - 2))
                r = db.execute("SELECT uid FROM calls WHERE id=(SELECT MAX(id) FROM calls WHERE chan=? AND kind='analog')", (self.id,)).fetchone()
                if r:
                    alerts.check_call(r["uid"])
        live.send({"t": "calls"})

    def mdc_ids(self, start, end):
        ids = list(dict.fromkeys(u for t, u, sig in list(self.mdc) if sig == "ptt" and start - 2 <= t <= end + 2))
        more = "" if len(ids) < 2 else "Also: " + ", ".join(f"{i:04X}" for i in ids[1:])
        return (ids[0] if ids else 0), more


# ---------------------------------------------------------------- digital and analog on one frequency
class Splitter:
    """Gives both decoders of a mixed channel the same signal, and the analog one only what is not digital.

    To an analog receiver a digital signal is a loud buzz with a carrier, so it would be recorded and played as a call.
    The analog decoder therefore runs a little late. By the time a piece of signal is its turn, the digital decoder has
    said whether it was digital, and then the analog one gets the quiet of the empty channel in its place."""
    LATE = .6            # seconds the analog half runs behind
    BEFORE, AFTER = .1, .3  # a digital line comes this long after the start of its frame at most, and the frame goes on this long
    PIECE = 960 * 4      # 20 ms of 48 kHz complex 16-bit samples

    def __init__(self, source, sinks, digital):
        self.source, self.digital, self.stopping = source, digital, False
        self.doors, self.clients = [self.door(p) for p in sinks], [None, None]
        self.waiting, self.quiet, self.power = collections.deque(), bytes(self.PIECE), None
        self.thread = threading.Thread(target=self.run, daemon=True)

    @staticmethod
    def door(port):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind(("127.0.0.1", port))
        s.listen(1)
        return s

    def give(self, n, data):
        c = self.clients[n]
        try:
            if c:
                c.sendall(data)
        except OSError:  # it stopped, or fell more than a second behind
            c.close()
            self.clients[n] = None

    def is_digital(self, at):
        return any(at - self.AFTER <= t <= at + self.LATE for t in list(self.digital))

    def learn_quiet(self, piece):
        """Remember the emptiest piece lately, to put where digital signals were. The analog squelch measures against it."""
        x = array.array("h", piece)[::37]
        power = sum(v * v for v in x) / len(x)
        if power and (self.power is None or power <= self.power):
            self.quiet, self.power = piece, power
        elif self.power:
            self.power *= 1.0005  # 3 dB in half a minute, so it follows the band

    def release(self, now):
        while self.waiting and self.waiting[0][0] <= now - self.LATE:
            at, piece = self.waiting.popleft()
            if self.is_digital(at):
                piece = self.quiet
            else:
                self.learn_quiet(piece)
            self.give(1, piece)

    def run(self):
        up, rest = None, b""
        while not self.stopping:
            if not up:
                try:
                    up, rest = socket.create_connection(("127.0.0.1", self.source), 1), b""
                except OSError:
                    pass
            for s in select.select(self.doors + ([up] if up else []), [], [], .02 if up else .3)[0]:
                if s is not up:
                    n, c = self.doors.index(s), s.accept()[0]
                    c.settimeout(1)
                    if self.clients[n]:
                        self.clients[n].close()
                    self.clients[n] = c
                    continue
                try:
                    data = up.recv(65536)
                except OSError:
                    data = b""
                if not data:
                    up.close()
                    up = None
                    break
                rest += data
                while len(rest) >= self.PIECE:
                    piece, rest = rest[:self.PIECE], rest[self.PIECE:]
                    self.give(0, piece)
                    self.waiting.append((time.time(), piece))
            self.release(time.time())
        for s in self.doors + self.clients + [up]:
            if s:
                s.close()

    def stop(self):
        self.stopping = True


class Side(Channel):
    """The analog half. Its calls, audio and troubles count as the channel's own."""
    tag = "a"

    def __init__(self, main, slot):
        super().__init__({**main.c, "mode": "analog"}, main.r, slot, True)
        self.main, self.trouble = main, ""

    def set(self, **kw):
        if "decoder" in kw:
            self.trouble = kw.get("message", "") if kw["decoder"] == "error" else ""
            self.main.set()

    def note(self, line):
        super().note(line)
        self.main.note(line and "Analog: " + line)

    def on_air(self, now):
        self.main.on_air(now)


class Mixed(Channel):
    """A channel with P25 or DMR and analog FM on the same frequency."""

    def __init__(self, c, r, slot, tuned, free):
        super().__init__(c, r, slot, tuned)
        self.own = {}
        self.side, twin = Side(self, next(free)), next(free)
        self.slots = {slot, self.side.slot, twin}
        self.tuner_port = TUNER_PORT + twin  # the tuner's own port; the two decoders connect to the splitter
        self.splitter = Splitter(self.tuner_port, [self.iq_port, self.side.iq_port], self.digital)

    def set(self, **kw):
        self.own.update({k: v for k, v in kw.items() if k in ("decoder", "message")})
        side = self.side and self.side.trouble
        if self.own.get("decoder") == "running" and side:
            kw = {**kw, "decoder": "error", "message": side}
        elif self.own:
            kw = {**self.own, **kw}
        super().set(**kw)

    def begin(self):
        self.splitter.thread.start()
        super().begin()
        self.side.begin()

    def stop(self):
        super().stop()
        self.side.stop()
        self.splitter.stop()

    def finish(self):
        super().finish()
        self.side.finish()
        self.splitter.thread.join(5)


# ---------------------------------------------------------------- several channels on one dongle
class Tuner:
    def __init__(self, r, chans):
        self.r, self.chans, self.stopping, self.wake, self.proc = r, chans, False, threading.Event(), None
        p = plan([c.c for c in chans])
        slot = {c.id: i for i, c in enumerate(chans)}
        self.stops = [[c["id"] for c in s["channels"]] for s in p["stops"]]
        self.argv = [TUNER, "-d", r["device"], "-s", str(p["rate"]), "-g", str(r["gain"]), "-p", str(r["ppm"]), "-b", str(int(r["bias_tee"])),
                     "-w", str(int(settings["scan_hang"] * 1000)), "-q", str(int(settings["scan_priority"] * 1000))]
        for c in chans:
            self.argv += ["-c", f"{c.tuner_port}:{c.freq}:{int(c.c['priority'])}"]
        for s in p["stops"]:
            self.argv += ["-t", f"{s['center']}:" + ",".join(str(slot[c["id"]]) for c in s["channels"])]
        tuners[r["id"]] = {"stops": self.stops, "stop": 0, "holding": False, "lap_ms": None, "error": "", "stuck": []}
        self.thread = threading.Thread(target=self.run, daemon=True)

    def begin(self):
        self.thread.start()

    def run(self):
        t, said = tuners[self.r["id"]], 0
        while not self.stopping:
            self.wake.clear()
            tail = collections.deque(maxlen=20)
            try:
                self.proc = subprocess.Popen(self.argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            except OSError as e:
                t["error"] = f"Cannot start the scanner: {e}"
                changed()
                self.wake.wait(30)
                continue
            for raw in self.proc.stdout:
                line = raw.decode("utf-8", "replace").strip()
                if not line.startswith("{"):
                    tail.append(line)
                    for c in self.chans:
                        c.note(line)
                    continue
                try:
                    s = json.loads(line)
                except ValueError:
                    continue
                new = {"stop": s["stop"], "holding": s["holding"], "error": "", "lap_ms": s["cycle_ms"] or t["lap_ms"], "dropped": s["dropped"],
                       "stuck": [self.chans[i].id for i, x in enumerate(s["stuck"]) if x]}
                show = (new["holding"], new["stop"] if new["holding"] else 0, new["stuck"]) != (t["holding"], t["stop"] if t["holding"] else 0, t["stuck"])
                t.update(new)
                if show or time.time() - said > 10:
                    said = time.time()
                    changed()
            code = self.proc.wait()
            if self.stopping:
                return
            text = "\n".join(tail).lower()
            t["error"] = next((x for words, x in Channel.EXPLAIN if any(w in text for w in words)),
                              tail[-1] if tail else f"The scanner stopped (exit code {code}).")
            changed()
            self.wake.wait(5)

    def stop(self):
        self.stopping = True
        self.wake.set()
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()

    def finish(self):
        self.thread.join(5)
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
        tuners.pop(self.r["id"], None)


# ---------------------------------------------------------------- keeping what runs equal to the settings
running, scanners, marks = {}, {}, {}
apply_lock = threading.Lock()
modem = mmdvm.Source(MODEM_PORT, on_modem, lambda text: [c.note(text) for c in list(running.values()) if c.r["source"] == "mmdvm"])


def active(c):
    return c["enabled"] and not (c["paused"] == -1 or c["paused"] > time.time())


def pause_loop():
    """Bring paused channels back when their time is up."""
    was = None
    while True:
        with lock:
            now = {c["id"] for c in settings["channels"] if active(c)}
        if was is not None and now - was:
            apply()
        was = now
        time.sleep(3)


hold_until = 0  # while someone labels dongles, nothing else may open them


def held():
    return time.time() < hold_until


def hold(on):
    """Let go of every dongle. The web page repeats this while it is open, so a closed page cannot leave monitoring off."""
    global hold_until
    before, hold_until = held(), time.time() + 60 if on else 0
    if held() == before:
        return
    if on:
        def watch():
            while held():
                time.sleep(1)
            apply()
        threading.Thread(target=watch, daemon=True).start()
    apply()


def write_serial(serial):
    """Store a new serial number in the only dongle plugged in. The rest of its settings stay, such as the model name."""
    if not re.fullmatch(r"[A-Za-z0-9]{3,16}", serial):
        raise Bad("Use 3 to 16 letters and digits, such as CW01.")
    if not held():
        raise Bad("The setup timed out and monitoring started again. Close this window and start over.")
    found = hardware.rtl_dongles()
    if len(found) != 1:
        raise Bad(f"{len(found)} dongles are plugged in. Leave only the one you are labeling.")
    if found[0]["problem"]:
        raise Bad(found[0]["problem"] + " Fix the driver under Hardware found first.")
    try:
        r = subprocess.run([EEPROM, "-d", "0", "-s", serial], input=b"y\n", stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise Bad(f"The serial number tool did not finish: {e}")
    text = r.stdout.decode("utf-8", "replace")
    if "successfully written" not in text:
        log("serial number:", text)
        raise Bad("This dongle has no memory to store a serial number in." if "No EEPROM" in text else
                  "ConvWatch could not open the dongle. Unplug it, plug it back in and try again." if "Failed to open" in text else
                  "The dongle did not accept the new serial number. Unplug it, plug it back in and try again.")


def apply(restart_all=False):
    """Start, stop or restart only the parts whose settings changed."""
    with apply_lock:
        with lock:
            receivers = {r["id"]: dict(r) for r in settings["receivers"]}
            chans = [dict(c) for c in settings["channels"] if active(c) and c["receiver"] in receivers
                     and not (held() and receivers[c["receiver"]]["source"] == "rtl")]
            scan = (settings["scan_hang"], settings["scan_priority"])
        want, share = {}, {}
        for r in receivers.values():
            cs = [c for c in chans if c["receiver"] == r["id"]]
            if r["source"] == "rtl" and (len(cs) > 1 or any(c["mode"] in MIXED for c in cs)):
                share[r["id"]] = json.dumps([r, scan, [(c["id"], c["frequency_mhz"], c["priority"]) for c in cs]])
            for c in cs:
                quiet = {k: v for k, v in c.items() if k not in ("name", "priority", "paused")}
                want[c["id"]] = json.dumps([quiet, r, r["id"] in share, share.get(r["id"])])
        gone = [i for i in running if restart_all or marks.get(i) != want.get(i)]
        loose = [r for r in scanners if restart_all or scanners[r][1] != share.get(r)]
        parts = [running[i] for i in gone] + [scanners[r][0] for r in loose]
        for p in parts:
            p.stop()
        for p in parts:
            p.finish()
        for i in gone:
            del running[i]
            status.pop(i, None)
        for r in loose:
            del scanners[r]
        board = next((r for r in receivers.values() if r["source"] == "mmdvm"), None)
        on = next((c for c in chans if board and c["receiver"] == board["id"]), None)
        modem.configure({"port": board["modem_port"], "baud": board["modem_baud"], "invert": board["modem_invert"], "level": board["modem_level"],
                         "freq": round(on["frequency_mhz"] * 1e6) + board["modem_offset"]} if on else None)
        fresh = []
        for c in chans:
            if c["id"] not in running:
                used = {n for x in running.values() for n in x.slots}
                free = (n for n in range(99) if n not in used)
                r = receivers[c["receiver"]]
                running[c["id"]] = (Mixed if c["mode"] in MIXED else Channel)(c, r, next(free), r["id"] in share, free)
                marks[c["id"]] = want[c["id"]]
                fresh.append(running[c["id"]])
            else:
                running[c["id"]].c.update(name=c["name"])
        for r in share:
            if r not in scanners:
                scanners[r] = (Tuner(receivers[r], [running[c["id"]] for c in chans if c["receiver"] == r]), share[r])
                scanners[r][0].begin()
                time.sleep(0.5)  # its ports have to be open before the decoders look for them
        for c in fresh:
            c.begin()
    changed()


def keys_changed():
    for c in list(running.values()):
        if c.mode not in ("analog", "am"):
            c.restart()


def shutdown():
    parts = [t[0] for t in scanners.values()] + list(running.values())
    for p in parts:
        p.stop()
    for p in parts:
        p.finish()


def tidy_journals():
    """Start fresh journals once every line of the old ones has been read."""
    for name in os.listdir(DATA):
        if re.fullmatch(r"journal(-\d+a?)?\.jsonl", name):
            try:
                if os.path.getsize(P(name)) == int(open(P(name[:-5] + "offset")).read()):
                    os.remove(P(name))
                    os.remove(P(name[:-5] + "offset"))
            except (OSError, ValueError):
                pass
