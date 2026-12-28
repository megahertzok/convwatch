"""Reads P25 signaling blocks the way a conventional channel uses them: sent by radios, with no trunking controller.

The same opcode can mean different things in each direction. Opcode 27 is an emergency alarm from a radio but a
"deny" from a trunked site, so a trunking decoder misreads it here.
"""

FUNCTIONS = {0x0000: "Radio check", 0x007D: "Radio detach", 0x007E: "Radio enable", 0x007F: "Radio inhibit"}


def message(kind, title, src, tgt, to_radio=True, status=None):
    return {"sig": kind, "title": title, "src": src, "tgt": tgt, "to_radio": to_radio, "status": status}


def status(value, src, tgt):
    user, unit = value >> 8, value & 0xFF  # TIA-102.AABC: user status, then unit status
    return message("status", "Status" + (f", unit status {unit}" if unit else ""), src, tgt, status=user)


def decode(line):
    """'CW-TSBK <12 bytes hex>' or 'CW-LC <9 bytes hex>' to a dict, or None when it is not worth a log row."""
    kind, _, text = line.partition(" ")
    try:
        d = bytes.fromhex(text)
    except ValueError:
        return None
    if kind == "CW-TSBK" and len(d) == 12:
        return tsbk(d)
    if kind == "CW-LC" and len(d) == 9:
        return link_control(d)
    return None


def tsbk(d):
    op, mfid = d[0] & 0x3F, d[1]
    word, a, b = int.from_bytes(d[2:4], "big"), int.from_bytes(d[4:7], "big"), int.from_bytes(d[7:10], "big")
    group = a & 0xFFFF
    if mfid in (0, 1):
        if op == 0x27:
            return message("emergency", "Emergency alarm", b, group, to_radio=False)
        if op in (0x18, 0x19):
            return status(word, b, a)
        if op == 0x1A:
            return message("status", "Status request", b, a)
        if op == 0x1C:
            return message("message", f"Short message {word:04X}", b, a)
        if op == 0x1F:
            return message("page", "Call alert (page)", b, a)
        if op == 0x20:
            return message("ack", "Acknowledged", b, a)
        if op == 0x24:  # a command names its target last, an answer names its sender last
            if word & 0x80 and word & 0x7F in FUNCTIONS:
                return message("function", FUNCTIONS[word & 0x7F] + " answered", b, a)
            return message("function", FUNCTIONS.get(word, f"Extended function {word:04X}"), a, b)
    elif mfid == 0x90 and op == 0x0A:
        return message("emergency", "Emergency alarm", b, group, to_radio=False)
    return message("other", f"Unrecognized signaling {op:02X}, maker {mfid:02X}, data {d[2:10].hex().upper()}", 0, 0)


def link_control(d):
    """Signaling carried inside or right after a voice transmission. Everything routine is ignored."""
    op, standard = d[0] & 0x3F, d[0] & 0x40 or d[1] in (0, 1)
    word, a, b = int.from_bytes(d[1:3], "big"), int.from_bytes(d[3:6], "big"), int.from_bytes(d[6:9], "big")
    if d[0] & 0x80:
        return None
    if not standard:
        return message("emergency", "Emergency alarm", b, a & 0xFFFF, to_radio=False) if d[1] == 0x90 and op == 0x0A else None
    if d[0] == 0x54:
        return status(word, b, a)
    if d[0] == 0x55:
        return message("message", f"Short message {word:04X}", b, a)
    if d[0] == 0x56:
        return message("page", "Call alert (page)", b, a)
    return None
