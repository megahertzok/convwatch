#!/usr/bin/env python3
"""Turns the installer's output into progress: a live screen in a terminal, and progress.json for the web page.

The installer prints lines that start with @@: "@@plan a b c", "@@more a b" (adds steps), "@@step a", "@@exit 0". Everything else is
ordinary output, kept in log.txt. How long each step took is remembered, so the next estimate fits this computer.
"""
import collections, json, os, re, select, shutil, signal, sys, time

TITLES = {"github": "Check GitHub", "packages": "System packages", "driver": "RTL-SDR driver", "decoder": "Compile the decoder", "download": "Download the decoder",
          "native": "Scanner and tone decoder", "backup": "Back up settings and call log", "service": "Set up the service",
          "restart": "Restart ConvWatch", "back": "Put the earlier version back", "serial": "Serial port", "tunnel": "Cloudflare tunnel"}
HEAD = {"install": "Installing", "update": "Updating", "check": "Checking for updates", "rollback": "Going back a version",
        "rtl-driver": "Repairing the receiver driver", "serial-setup": "Setting up the serial port", "tunnel-on": "Starting the tunnel",
        "tunnel-off": "Turning off the tunnel", "tunnel-forget": "Removing the tunnel token"}
GUESS = {"github": 3, "packages": 45, "driver": 40, "native": 6, "download": 10, "backup": 3, "service": 5, "restart": 8}  # seconds, for a first run


def guess(step):
    if step == "decoder":
        return (1500 if os.uname().machine == "aarch64" else 300) * 4 / max(1, min(4, os.cpu_count() or 1))
    return GUESS.get(step, 8)


class Progress:
    def __init__(self, action, known):
        self.action, self.known, self.start = action, known, time.time()
        self.steps, self.open, self.now, self.begun = [], True, None, self.start
        self.took, self.count, self.runs, self.best, self.code = {}, None, 0, 0.0, None
        self.compile_from, self.full = None, False

    def expect(self, step):
        return max(1.0, self.known.get(step) or guess(step))

    def line(self, text):
        """Returns True for a line meant only for us."""
        if text.startswith("@@"):
            word, *rest = text[2:].split()
            if word in ("plan", "more"):
                self.steps += [s for s in rest if s not in self.steps]
                self.open = word == "plan" and rest == ["github"]
            elif word == "step" and rest:
                self.finish()
                self.now, self.begun, self.count, self.runs, self.compile_from = rest[0], time.time(), None, 0, None
                if self.now not in self.steps:  # not foreseen: it belongs before whatever is still to come
                    at = next((i for i, s in enumerate(self.steps) if s not in self.took), len(self.steps))
                    self.steps.insert(at, self.now)
            elif word == "before" and rest:
                at = self.steps.index(rest[0]) if rest[0] in self.steps else len(self.steps)
                self.steps[at:at] = [s for s in rest[1:] if s not in self.steps]
            elif word == "count":
                self.count = (int(rest[0]), int(rest[1]))
            elif word == "exit":
                self.finish()
                self.code = int(rest[0])
            return True
        m = re.match(r"\[(\d+)/(\d+)\]", text)
        if self.now == "decoder" and (m or text.startswith("ninja: no work")):
            a, b = (int(m[1]), int(m[2])) if m else (1, 1)
            if not self.count or b != self.count[1]:  # the voice library compiles first, then the decoder itself
                self.runs += 1
                self.compile_from = (time.time(), a)
            self.count = (a, b)
            self.full = self.full or b > 400
        return False

    def finish(self):
        if self.now:
            self.took[self.now] = time.time() - self.begun
            self.now = None

    def part(self):
        """How much of the current step is done, 0 to 1, and how many seconds it has left."""
        spent, expect = time.time() - self.begun, self.expect(self.now)
        if self.now == "decoder" and self.count and self.runs > 1:
            a, b = self.count
            t0, a0 = self.compile_from
            done = 0.05 + 0.95 * a / b
            if a - a0 >= max(5, b * 0.04):  # measured beats guessed
                return done, (time.time() - t0) / (a - a0) * (b - a) + 5
            return done, max(expect - spent, expect * (1 - done))
        if self.now == "download" and self.count:
            a, b = self.count
            return min(0.97, a / max(b, 1)), spent / max(a, 1) * (b - a) + 1 if a > b * 0.03 else expect
        f = min(0.95, spent / expect)
        return (min(f, 0.05), max(expect - spent, expect * 0.3)) if self.now == "decoder" else (f, max(expect - spent, 1))

    def state(self):
        total = sum(self.took.get(s, self.expect(s)) for s in self.steps) or 1
        done = sum(self.took.get(s, 0) for s in self.steps)
        left = sum(self.expect(s) for s in self.steps if s not in self.took and s != self.now)
        if self.now:
            f, more = self.part()
            left += more
            done += f * more / max(0.05, 1 - f) if self.now == "download" or self.now == "decoder" and self.count and self.runs > 1 else f * self.expect(self.now)
            total = done + left
        pct = 0 if self.open else min(99, 100 * done / max(total, 1))
        self.best = 100 if self.code == 0 else max(self.best, pct)  # a bar that moves backward helps nobody
        return {"action": self.action, "pct": int(self.best), "left": None if self.open else round(left), "step": self.now, "time": int(time.time()),
                "count": self.count if self.now == "download" or self.now == "decoder" and self.runs > 1 else None, "done": self.code is not None,
                "steps": [{"id": s, "title": TITLES.get(s, s), "took": round(self.took[s]) if s in self.took else None} for s in self.steps]}


def span(s):
    s = int(s)
    return f"{s} s" if s < 60 else f"{s // 60} min {s % 60:02d} s" if s < 600 else f"{s // 60} min"


def left_text(s):
    if s is None:
        return "working out the time"
    return "a few seconds left" if s < 10 else "under a minute left" if s < 55 else f"about {max(1, round(s / 60))} min left"


class Screen:
    """Redraws a few lines in place."""

    def __init__(self, version):
        self.version, self.lines, self.tick = version, 0, 0
        self.color = not os.environ.get("NO_COLOR")
        self.fancy = os.environ.get("CW_UTF8") == "1"

    def paint(self, code, text):
        return f"\x1b[{code}m{text}\x1b[0m" if self.color else text

    def bar(self, pct, width):
        full = pct / 100 * width
        if not self.fancy:
            return "[" + "#" * int(full) + "." * (width - int(full)) + "]"
        whole, out = int(full), ""
        for i in range(whole):  # teal into green
            k = i / max(1, width - 1)
            out += self.paint(f"38;2;{int(40 + 34 * k)};{int(180 + 42 * k)};{int(190 - 62 * k)}", "█")
        if whole < width:
            out += self.paint("38;2;74;222;128", " ▏▎▍▌▋▊▉"[int((full - whole) * 8)]) + self.paint("38;5;238", "░" * (width - whole - 1))
        return out

    def draw(self, s, tail, failed=False):
        cols = min(shutil.get_terminal_size((80, 24)).columns, 92)
        self.tick += 1
        spin = ("⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏" if self.fancy else "|/-\\")
        ok, no, dot = ("✓", "✗", "·") if self.fancy else ("+", "x", ".")
        head = HEAD.get(s["action"], "Working")
        rows = ["", "  " + self.paint("1;38;2;74;222;128", "ConvWatch") + "  " + self.paint("1", head) + (self.paint("2", f"  {self.version}") if self.version else ""), ""]
        for x in s["steps"]:
            name = x["title"]
            if x["took"] is not None:
                rows.append("  " + self.paint("32", ok) + f" {name:<32}" + self.paint("2", span(x["took"]) if x["took"] else ""))
            elif x["id"] == s["step"]:
                note = "" if not s["count"] else "{:.1f} of {:.1f} MB".format(*(n / 1e6 for n in s["count"])) if s["step"] == "download" else "{} of {} files".format(*s["count"])
                rows.append("  " + (self.paint("31", no) if failed else self.paint("36", spin[self.tick % len(spin)])) + " " + self.paint("1", f"{name:<32}") + self.paint("2", note))
            else:
                rows.append(self.paint("2", f"  {dot} {name}"))
        rows += ["", "  " + self.bar(s["pct"], max(10, cols - 34)) + f" {s['pct']:>3}%  " + ("" if s["done"] else left_text(s["left"])),
                 "", self.paint("2", "  " + "".join(c for c in (tail[-1] if tail and not s["done"] else "") if c.isprintable())[:cols - 4])]
        out = (f"\x1b[{self.lines}A" if self.lines else "") + "".join(f"\r\x1b[2K{r}\n" for r in rows) + "\x1b[J"
        self.lines = len(rows)
        sys.stdout.write(out)
        sys.stdout.flush()


def load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save(path, data):
    with open(path + ".tmp", "w") as f:
        json.dump(data, f)
    os.chmod(path + ".tmp", 0o644)
    os.replace(path + ".tmp", path)


def main():
    folder, action, version = sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else ""
    P = lambda n: os.path.join(folder, n)
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl-C reaches the installer too; stay to report how it ended
    times = load(P("timings.json"))
    p, tail = Progress(action, times), collections.deque(maxlen=15)
    screen = Screen(version) if sys.stdout.isatty() and not os.environ.get("CW_VERBOSE") else None
    buf, last, wrote = b"", 0, 0
    if screen:
        sys.stdout.write("\x1b[?25l")
    try:
        with open(P("log.txt"), "a", errors="replace") as log:
            while True:
                ready = select.select([0], [], [], 0.12)[0]
                if ready:
                    data = os.read(0, 65536)
                    if not data:
                        break
                    buf += data
                    *lines, buf = buf.replace(b"\r", b"\n").split(b"\n")
                    for raw in lines:
                        text = re.sub(r"\x1b\[[0-9;?]*[A-Za-z]", "", raw.decode("utf-8", "replace")).rstrip()
                        if p.line(text):
                            wrote = 0  # a new step shows at once
                            continue
                        log.write(text + "\n")
                        if text.strip():
                            tail.append(text.strip())
                        if not screen:
                            print(text, flush=True)
                    log.flush()
                now = time.time()
                if now - wrote > 1:
                    wrote = now
                    save(P("progress.json"), p.state())
                if screen and now - last > 0.1:
                    last = now
                    screen.draw(p.state(), tail)
        failed = p.code != 0
        save(P("progress.json"), {**p.state(), "failed": failed})
        if screen:
            if failed and p.now is None and p.took:  # the step that was running is the one that broke
                p.now = list(p.took)[-1]
                del p.took[p.now]
            screen.draw(p.state(), tail, failed)
            if failed:
                print("\n  " + screen.paint("1;31", "That did not work.") + " The last lines were:\n\n    " + "\n    ".join(tail) + f"\n\n  Everything it printed is in {P('log.txt')}\n")
            else:
                print("  Finished in " + span(time.time() - p.start) + ".\n")
    finally:
        if screen:
            sys.stdout.write("\x1b[?25h")
            sys.stdout.flush()
    if p.code == 0:
        # A step with nothing to compile says nothing about how long a real one takes.
        times.update({s: round(t, 1) for s, t in p.took.items() if s != "decoder" or p.full})
        save(P("timings.json"), times)


if __name__ == "__main__":
    main()
