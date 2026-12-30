"""Morse code sent as a tone on analog and AM channels, such as the station ID of a repeater.

Every 10 ms piece of a recording is first checked for holding one clean tone, which costs little. Where enough pieces
agree on a pitch, that stretch is measured again at exactly that pitch, and read.
Speed is found from the lengths themselves. What does not have the rhythm of Morse is dropped, and so is a single
letter, because the courtesy beeps of repeaters look like one.
"""
import array, collections, math, operator, re

RATE, BLOCK, HOP, WINDOW = 8000, 80, 40, 128  # samples: 10 ms to look for a tone, 5 ms steps of 16 ms to measure it
LOW, HIGH = 300, 2000
END = 2.0                 # seconds without the tone that end a message. A word gap at 5 words a minute is 1.7
ENOUGH = 15               # clean pieces that are worth a closer look
NOISY = .25               # how much else may be in a block next to the tone
MISFIT = .2               # how far lengths may be from 1, 3 and 7 dots, on average
CODE = dict(zip(""".- -... -.-. -.. . ..-. --. .... .. .--- -.- .-.. -- -. --- .--. --.- .-. ... - ..- ...- .-- -..- -.-- --..
----- .---- ..--- ...-- ....- ..... -.... --... ---.. ----. -..-. .-.-.- --..-- ..--.. -....- -...- .-.-. .--.-.""".split(),
                "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/.,?-=+@"))


def clean(x):
    """The pitch of a block that holds one clean tone, else 0. A steady sine obeys x[n] + x[n-2] = a * x[n-1]."""
    mid, both = x[1:-1], array.array("i", map(operator.add, x[2:], x))
    power = sum(map(operator.mul, mid, mid))
    if power < len(mid) * 100 ** 2:
        return 0
    cross = sum(map(operator.mul, both, mid))
    a = cross / power
    if abs(a) >= 1.98 or sum(map(operator.mul, both, both)) - a * cross > NOISY * power:
        return 0
    f = math.acos(a / 2) * RATE / (2 * math.pi)
    return f if LOW <= f <= HIGH else 0


def strength(x, f):
    """How strong the tone f is, every 5 ms."""
    w = 2 * math.pi * f / RATE
    shape = [.5 - .5 * math.cos(2 * math.pi * (i + .5) / WINDOW) for i in range(WINDOW)]
    c, s = [h * math.cos(w * i) for i, h in enumerate(shape)], [h * math.sin(w * i) for i, h in enumerate(shape)]
    return [math.hypot(sum(map(operator.mul, p, c)), sum(map(operator.mul, p, s))) for p in (x[i:i + WINDOW] for i in range(0, len(x) - WINDOW, HOP))]


def runs(level):
    """[on, steps] in turn, starting and ending with on. Specks shorter than 15 ms are taken as part of what is around them."""
    top = sorted(level)[int(len(level) * .9)] if level else 0
    out, on = [], False
    for v in level:
        on = v > top * (.4 if on else .55)
        if out and out[-1][0] == on:
            out[-1][1] += 1
        else:
            out.append([on, 1])
    whole = []
    for on, n in out:
        if whole and (n < 3 or whole[-1][0] == on):
            whole[-1][1] += n
        else:
            whole.append([on, n])
    while whole and not whole[0][0]:
        whole.pop(0)
    while whole and not whole[-1][0]:
        whole.pop()
    return whole


def read(parts):
    """The text of a list of runs, or "" if it is not Morse."""
    marks, gaps = [n for on, n in parts if on], [n for on, n in parts if not on]
    if len(marks) < 5 or max(marks) > 160:  # nobody holds a dash for .8 s
        return ""
    best = (9, 0)
    for u in range(40, 520, 2):  # a dot in tenths of a step: 20 to 260 ms, or 60 to 5 words a minute
        u *= .1
        cost = sum(min(abs(n / u - 1), abs(n / u - 3) / 2) for n in marks) / len(marks)
        cost += sum(min(abs(n / u - 1), abs(n / u - 3) / 2, max(0, 5 - n / u) / 2) for n in gaps) / len(gaps)
        best = min(best, (cost / 2, u))
    cost, u = best
    if cost > MISFIT:
        return ""
    parts, marks = list(parts), marks[:]
    while len(parts) > 2 and parts[0][1] < u / 2:  # the end of something that was on before
        parts, marks = parts[2:], marks[1:]
    # Filters and noise can make every mark a little longer and every gap shorter, or the other way around.
    dots, dashes = [n for n in marks if n < 2 * u], [n for n in marks if n >= 2 * u]
    if not dots or not dashes:
        return ""
    middle = (sum(dots) / len(dots) + sum(dashes) / len(dashes)) / 2
    short = [n for n in gaps if n < 2 * u]
    small = sum(short) / len(short) if short else u
    # Many senders stretch the gaps between letters so a slow listener can follow, so the word gap is judged against those.
    letter = sorted(n for n in gaps if 2 * u <= n)
    usual = letter[(len(letter) - 1) // 2] if letter else 3 * u
    word = max(5 * u, usual * 1.6) if usual < 6 * u else 5 * u if usual < 5 * u else usual * 1.6
    words, sign = [[]], ""
    for on, n in parts + [[False, 0]]:
        if on:
            sign += "." if n < middle else "-"
        elif n == 0 or n >= small + u:
            words[-1].append(CODE.get(sign, "?"))
            sign = ""
            if n >= word:
                words.append([])
    text = " ".join("".join(w) for w in words)
    # Speech and noise now and then have the rhythm of the shortest letters, never of a call sign.
    letters = text.replace(" ", "")
    if len(letters) < 3 or letters.count("?") * 5 > len(letters) or \
            sum(x not in "ETIMSAN?" for x in letters) < (1 if len(letters) > 3 and "?" not in letters and re.search(r"\d", letters) else 2):
        return ""
    return text


def find(sound):
    """Every message in 8 kHz samples: [text, first sample, end, pitch]."""
    tones = [(i, f) for i in range(0, len(sound) - BLOCK + 1, BLOCK) if (f := clean(sound[i:i + BLOCK]))]
    out = []
    while len(tones) >= ENOUGH:
        # Speech has a clean moment here and there, so go by the pitch that most blocks agree on.
        count = collections.Counter(round(f / 25) for _, f in tones)
        k = max(count, key=lambda k: count[k - 1] + count[k] + count[k + 1])
        mine = [t for t in tones if abs(t[1] - k * 25) <= 40]
        tones = [t for t in tones if abs(t[1] - k * 25) > 40]
        if len(mine) < ENOUGH:
            break
        begin = 0
        for i in range(1, len(mine) + 1):
            if i == len(mine) or mine[i][0] - mine[i - 1][0] > END * RATE:
                if i - begin >= ENOUGH and (got := decode(sound, mine[begin][0], mine[i - 1][0], sorted(f for _, f in mine[begin:i])[(i - begin) // 2])):
                    out.append(got)
                begin = i
    clear = []  # the filter hears a loud tone at the pitch next to it too, so of two at once the first, stronger one counts
    for m in out:
        if all(m[2] <= x[1] or m[1] >= x[2] for x in clear):
            clear.append(m)
    return sorted(clear, key=lambda m: m[1])


def decode(sound, a, b, f):
    a, b = max(0, a - RATE // 10), b + RATE // 10
    parts = runs(strength(sound[a:b], f))
    # Whatever came just before, such as speech or a beep, may hang on to the front. Try again after each longer pause.
    for i in [0] + [i + 1 for i, (on, n) in enumerate(parts) if not on and n >= 40][:12]:
        if text := read(parts[i:]):
            return [text, a, min(len(sound), b), round(f)]
