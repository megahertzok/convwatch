"""Receive-only MMDVM source: P25 frames from the modem become 48 kHz audio for DSD-neo.

The modem is set to P25 receive at zero RF power and is never sent a frame to transmit.
"""
import glob, math, os, queue, select, socket, struct, termios, threading, time

VERSION, STATUS, CONFIG, MODE, FREQ, P25_HDR, P25_LDU, P25_LOST, ACK, NAK = 0, 1, 2, 3, 4, 0x30, 0x31, 0x32, 0x70, 0x7F
BAUDS = {115200: termios.B115200, 230400: termios.B230400, 460800: termios.B460800}
SYNC = bytes.fromhex("5575F5FF77FF")
FRAME_BYTES = {0x0: 99, 0x3: 18, 0x5: 216, 0x7: 90, 0xA: 216, 0xF: 54}  # by DUID


class ModemError(Exception):
    pass


def ports():
    """Serial ports a modem could be on. Listing them does not touch the hardware."""
    out, seen = [], set()
    for path in sorted(glob.glob("/dev/serial/by-id/*")) + ["/dev/ttyAMA0", "/dev/serial0"] + \
            sorted(glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyUSB*")):
        real = os.path.realpath(path)
        if os.path.exists(path) and real not in seen:
            seen.add(real)
            out.append(path)
    return out


class Port:
    def __init__(self, path, baud):
        try:
            self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        except PermissionError:
            raise ModemError(f"No permission to open {path}.")
        except OSError as e:
            raise ModemError(f"Cannot open {path}: {e.strerror}.")
        try:
            a = termios.tcgetattr(self.fd)
            a[0] = a[1] = a[3] = 0
            a[2] = termios.CS8 | termios.CREAD | termios.CLOCAL
            a[4] = a[5] = BAUDS[baud]
            termios.tcsetattr(self.fd, termios.TCSANOW, a)
            termios.tcflush(self.fd, termios.TCIOFLUSH)
        except termios.error as e:
            self.close()
            raise ModemError(f"{path} is not a usable serial port ({e.args[-1]}).")
        self.buf = b""

    def close(self):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None

    def send(self, kind, data=b"", start=0xE0):
        os.write(self.fd, bytes([start, len(data) + 3, kind]) + data)

    def frame(self, timeout, start=0xE0):
        """The next (type, payload), or None on timeout."""
        end = time.monotonic() + timeout
        while True:
            i = self.buf.find(bytes([start]))
            self.buf = self.buf[i:] if i >= 0 else b""
            if len(self.buf) >= 3:
                n = self.buf[1]
                if n < 3:
                    self.buf = self.buf[1:]
                    continue
                if len(self.buf) >= n:
                    f, self.buf = self.buf[:n], self.buf[n:]
                    return f[2], f[3:]
            left = end - time.monotonic()
            if left <= 0 or not select.select([self.fd], [], [], left)[0]:
                return None
            chunk = os.read(self.fd, 4096)
            if not chunk:
                raise ModemError("The modem was disconnected.")
            self.buf += chunk

    def wait(self, kinds, timeout):
        end = time.monotonic() + timeout
        while (left := end - time.monotonic()) > 0:
            f = self.frame(left)
            if f and f[0] in kinds:
                return f
        return None


def version(port, tries=3):
    for _ in range(tries):
        port.send(VERSION)
        f = port.wait({VERSION}, 1)
        if f and len(f[1]) > 1:
            proto = f[1][0]
            text = f[1][1:] if proto == 1 else f[1][20:]
            return proto, text.split(b"\0")[0].decode("ascii", "replace").strip()
    return None


def probe(path):
    """Ask one port whether an MMDVM modem answers. Returns a dict, or None."""
    for baud in (115200, 460800):
        try:
            p = Port(path, baud)
        except ModemError as e:
            return {"port": path, "error": str(e)}
        try:
            v = version(p, 2)
            if not v:
                time.sleep(1.5)  # USB boards reset when the port opens
                v = version(p, 1)
            if v:
                return {"port": path, "baud": baud, "name": v[1]}
            p.buf = b""
            p.send(VERSION, start=0xFE)
            if p.frame(0.5, start=0xFE):
                return {"port": path, "error": "This board runs DVM firmware. ConvWatch needs standard MMDVM firmware."}
        except (ModemError, OSError):
            return None
        finally:
            p.close()
    return None


# ---------------------------------------------------------------- bits to audio
def _shapes():
    """Ten samples for every run of six symbols: raised-cosine pulses, as a receiver's discriminator shows them."""
    def pulse(t):
        if abs(t) < 1e-9:
            return 1.0
        d = 1 - (0.4 * t) ** 2
        s = math.sin(math.pi * t) / (math.pi * t)
        return s * (math.pi / 4 if abs(d) < 1e-9 else math.cos(0.2 * math.pi * t) / d)
    level = (1, 3, -1, -3)  # dibits 00 01 10 11
    w = [[pulse(k / 10 + 2 - s) for s in range(6)] for k in range(10)]
    out = []
    for n in range(4096):
        sy = [level[n >> (10 - 2 * i) & 3] for i in range(6)]
        out.append(struct.pack("<10h", *(int(3000 * sum(a * b for a, b in zip(sy, row))) for row in w)))
    return out


class Shaper:
    table = None

    def __init__(self):
        if Shaper.table is None:
            Shaper.table = _shapes()
        self.reg = 0

    def audio(self, data):
        out, reg = [], self.reg
        for byte in data:
            for shift in (6, 4, 2, 0):
                reg = (reg << 2 | byte >> shift & 3) & 4095
                out.append(self.table[reg])
        self.reg = reg
        return b"".join(out)


def cut(data):
    """Trim one modem frame to its real length: a terminator arrives padded to a voice frame."""
    if len(data) < 14:
        return b""
    return SYNC + data[6:FRAME_BYTES.get(data[7] & 15, 0)] if data[7] & 15 in FRAME_BYTES else b""


class Source:
    """Runs the modem and serves its audio to one DSD-neo on a local TCP port."""

    def __init__(self, tcp_port, on_state, note):
        self.tcp_port, self.on_state, self.note = tcp_port, on_state, note
        self.q, self.cfg, self.changed = queue.Queue(200), None, threading.Event()

    def configure(self, cfg):
        """cfg: dict(port, baud, freq, invert, level) or None to release the modem."""
        self.cfg = cfg
        self.changed.set()

    def start(self):
        for fn in (self.modem_loop, self.audio_loop):
            threading.Thread(target=fn, daemon=True).start()

    def setup(self, p, c):
        time.sleep(2)  # boards reset when the port opens
        v = version(p, 5)
        if not v:
            raise ModemError(f"No MMDVM modem answered on {c['port']}.")
        self.note(f"MMDVM modem: {v[1]} (protocol {v[0]})")
        rx = struct.pack("<I", c["freq"])
        data = b"\0" + rx + rx + b"\0" + struct.pack("<I", 433000000)
        p.send(FREQ, data[:9] if v[1].startswith("DVMEGA") else data)
        f = p.wait({ACK, NAK}, 2)
        if not f:
            raise ModemError("The modem did not accept the frequency.")
        if f[0] == NAK:
            raise ModemError("The modem refused this frequency. Hotspot boards only tune parts of the 144, 222, "
                             "420 and 900 MHz ranges. An RTL-SDR has no such limit.")
        flags, level = 0x80 | (1 if c["invert"] else 0), round(c["level"] * 2.55)
        if v[0] == 1:
            b = bytearray(23)
            b[0], b[1], b[2], b[4], b[8], b[13], b[14] = flags, 0x08, 10, level, 128, 128, 128
        else:
            b = bytearray(37)
            b[0], b[1], b[3], b[5], b[6], b[7], b[28] = flags, 0x08, 10, 128, 128, level, 128
        p.send(CONFIG, bytes(b))
        f = p.wait({ACK, NAK}, 2)
        if not f or f[0] == NAK:
            raise ModemError("The modem refused its configuration. Its firmware may be built without P25.")
        p.send(MODE, b"\x04")
        p.wait({ACK, NAK}, 1)
        return v[1]

    def modem_loop(self):
        while True:
            self.changed.clear()
            c = self.cfg
            if not c:
                self.changed.wait()
                continue
            p = None
            try:
                p = Port(c["port"], c["baud"])
                self.on_state(True, self.setup(p, c))
                poll = heard = time.monotonic()
                while not self.changed.is_set():
                    f = p.frame(0.25)
                    now = time.monotonic()
                    if now - poll > 0.25:
                        p.send(STATUS)
                        poll = now
                    if f:
                        heard = now
                        if f[0] in (P25_HDR, P25_LDU):
                            frame = cut(f[1][1:])
                            if frame:
                                try:
                                    self.q.put_nowait(frame)
                                except queue.Full:
                                    pass
                    elif now - heard > 5:
                        raise ModemError("The modem stopped responding.")
            except (ModemError, OSError, termios.error) as e:
                self.on_state(False, str(e) if isinstance(e, ModemError) else f"Modem error: {e}")
                self.changed.wait(10)
            finally:
                if p:
                    p.close()

    def audio_loop(self):
        srv = socket.create_server(("127.0.0.1", self.tcp_port))
        while True:
            conn, _ = srv.accept()
            shaper, last = Shaper(), 0.0
            try:
                while True:
                    try:
                        frame = self.q.get(timeout=0.1)
                        conn.sendall(shaper.audio(frame))
                        last = time.monotonic()
                    except queue.Empty:
                        # Frames arrive a whole frame late, so only a long pause means the channel is idle.
                        if time.monotonic() - last > 0.5:
                            shaper.reg = 0
                            conn.sendall(bytes(9600))
            except OSError:
                conn.close()
