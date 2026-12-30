"""Quick Call II tones in P25 voice.

The voice coder of P25 is made for speech. It turns a steady tone into a narrow, wandering one that can sit a few percent
off, while pager tones are only 3 percent apart. So this looks for two steady tones in a row the way a person would, takes
the average of each, and prefers a pair that is already known over the nearest one in the table.
Analog channels use native/tones.c, which is exact.
"""
import array, math, operator

BLOCK, RATE = 400, 8000  # 50 ms
STEADY = .07             # a block this far from the tone so far belongs to another one
WIDTH = 350              # Hz. Speech spreads its energy wider than that, or does not hold still
KNOWN, AGAIN = .05, .03  # how far off a tone may be from a pair in the list, and from one heard before


def pitch(x):
    """The frequency of a block that holds one tone, else 0.

    One steady sine obeys x[n] + x[n-2] = a * x[n-1]. What is left over tells how wide the sound really is."""
    mid, both = x[1:-1], array.array("i", map(operator.add, x[2:], x))
    power = sum(map(operator.mul, mid, mid))
    if power < len(mid) * 150 ** 2:
        return 0
    cross = sum(map(operator.mul, both, mid))
    a, own = cross / power, sum(map(operator.mul, both, both))
    if abs(a) >= 1.99:
        return 0
    w = math.acos(a / 2)
    if math.sqrt(max(0, own - a * cross) / power) / (2 * math.sin(w)) * RATE / (2 * math.pi) > WIDTH:
        return 0
    f = w * RATE / (2 * math.pi)
    return f if 245 <= f <= 2600 else 0


class Ear:
    def __init__(self, heard):
        self.heard, self.rest = heard, array.array("h")
        self.before, self.now, self.odd, self.gap = [], [], [], 0  # pitches of the tone before, of this one, and of blocks that did not fit

    def feed(self, pcm):
        """8 kHz samples."""
        self.rest.extend(pcm)
        while len(self.rest) >= BLOCK:
            x, self.rest = self.rest[:BLOCK], self.rest[BLOCK:]
            self.block(pitch(x))

    def quiet(self):
        """The transmission is over."""
        self.rest = array.array("h")
        self.finish()
        self.before = []

    def block(self, f):
        if self.now and f and abs(f / mean(self.now) - 1) <= STEADY:
            self.now += [f]
            self.odd = []
            return
        self.odd.append(f)
        if self.now and len(self.odd) < (3 if f else 5):
            return  # one lost frame, or the half block where one tone becomes the other
        fresh = [p for p in self.odd if p]
        if self.now:
            self.finish()
        self.now = fresh[-1:]
        for p in reversed(fresh[:-1]):
            if abs(p / mean(self.now) - 1) > STEADY:
                break
            self.now.append(p)
        self.odd = [] if f else self.odd[-5:]
        if len(self.odd) == 5 and not any(self.odd):
            self.before = []

    def finish(self):
        a, b = len(self.before) * BLOCK / RATE, len(self.now) * BLOCK / RATE
        if .5 <= a <= 1.8 and 1.6 <= b <= 5.5:
            self.heard(mean(self.before), mean(self.now))
            self.before = []
        elif b >= 5:
            self.heard(mean(self.now), 0)
            self.before = []
        elif b >= .15:
            self.before = self.now
        self.now, self.odd = [], []


def mean(v):
    return sum(v) / len(v)


def off(tone, other):
    """How far two pairs are apart, by the worse of the two tones. A pair and a single tone never match."""
    return max(abs(x / y - 1) if y else 0 for x, y in zip(tone, other)) if bool(tone[1]) == bool(other[1]) else 1


def name(tone, known, again, reeds):
    """What to call what was heard: a pair from the list, else one that was heard before, else the nearest in the table."""
    for pairs, limit in ((known, KNOWN), (again, AGAIN)):
        best = min(pairs, key=lambda p: off(tone, p), default=None)
        if best and off(tone, best) <= limit:
            return best
    near = lambda f: min(reeds, key=lambda r: abs(math.log(r / f))) if f else 0
    return near(tone[0]), near(tone[1])
