"""Reads P25 signaling the way a conventional channel uses it: sent by radios, with no trunking controller.

The same opcode can mean different things in each direction. Opcode 27 is an emergency alarm from a radio but a
"deny" from a trunked site, so a trunking decoder misreads it here. Every message becomes a row in the signaling log.
Only the few that matter day to day (see CALL_LOG) are also listed with the calls.
"""
import re

# Labels that rest on observation instead of a published document. Change the wording or confidence here only:
# log rows store the name on the left, so old rows follow along.
OBSERVED = {
    "talk_permit": {
        "label": "Talk Permit Request (Motorola)",
        "confidence": "high",
        "basis": "Matched to real radio traffic, not published documentation.",
    },
    **{sig: {"label": label, "confidence": "high", "basis": "Matched to real radio traffic, not published documentation."}
       for sig, label in (("dvrs_register", "DVRS registration request (Motorola)"), ("monitor", "Remote monitor"), ("disable", "Radio disable"), ("enable", "Radio enable"))},
    # On the air this looked like the answer to a DVRS registration. Open source decoders read the same bytes as a radio
    # finishing its transmission. When a voice call follows it, the signaling log says so, which points to a grant.
    "dvrs_grant": {
        "label": "DVRS grant or end of transmission (Motorola)",
        "confidence": "low",
        "basis": "Seen on real radio traffic. Other decoders read it as a radio finishing. A call right after it points to a grant.",
    },
}
LINK_SECONDS = 2.0  # a request to talk is tied to a call from the same radio that starts this soon after it
LINKED = ("talk_permit", "dvrs_register", "dvrs_grant")
CALL_LOG = ("emergency", "status", "message", "page", "ack", "function", "monitor", "disable", "enable")

FUNCTIONS = {0x0000: "Radio check", 0x007D: "Radio detach", 0x007E: "Radio enable", 0x007F: "Radio inhibit"}
MAKERS = {0x00: "Standard", 0x01: "Standard", 0x68: "Kenwood", 0x90: "Motorola", 0xA4: "Harris", 0xD8: "Tait"}
FROM_RADIO = {  # TIA-102.AABC, inbound signaling packet names
    0x00: "Group voice request", 0x04: "Unit to unit voice request", 0x05: "Unit to unit answer", 0x08: "Phone call request",
    0x10: "Data service request", 0x11: "Group data request", 0x12: "Packet data request", 0x13: "Packet data page answer",
    0x14: "Packet data reconnect request", 0x1D: "Radio monitor request", 0x21: "Cancel request",
    0x28: "Group affiliation", 0x29: "Group affiliation query answer", 0x2B: "Unit deregistration", 0x2C: "Unit registration",
    0x2D: "Location registration", 0x2E: "Authentication query answer", 0x2F: "Authentication answer",
    0x30: "Protection parameter request", 0x32: "Channel identifier request", 0x36: "Roaming address request",
    0x37: "Roaming address answer"}
# Only a trunked site repeats these. Hearing one means other opcodes on the channel have their trunked meanings.
TRUNKED_SITE = {0x33, 0x34, 0x35, 0x39, 0x3A, 0x3B, 0x3C, 0x3D}
LINK_CONTROL = {
    0x00: "Group voice", 0x02: "Group voice channel update", 0x03: "Unit to unit voice", 0x04: "Group voice channel update, explicit",
    0x05: "Unit to unit answer request", 0x06: "Phone call", 0x07: "Phone answer request", 0x09: "Source ID extension",
    0x0F: "Call ended", 0x10: "Group affiliation query", 0x11: "Registration command", 0x12: "Authentication command",
    0x13: "Status query", 0x17: "Extended function command", 0x18: "Channel identifier update", 0x20: "Control channel broadcast",
    0x22: "Adjacent site", 0x23: "Site status", 0x24: "Network status"}
# Only the inside of these data packets is kept. The rest can carry keys (OTAR, also as plain packet data), messages or, if a key for it is
# loaded, what the decoder decrypted, so of those only the header reaches the log.
OPEN_SAP = {5, 6, 32, 34, 61}
SAP = {0: "User data", 1: "Encrypted user data", 2: "Circuit data", 4: "Packet data", 5: "Address resolution", 6: "Packet data control",
       31: "Extended addressing", 32: "Registration and authorization", 34: "System configuration", 40: "Key management (OTAR)", 41: "Encrypted key management (OTAR)", 48: "Location",
       61: "Trunking control", 63: "Encrypted trunking control"}
ALG = {0x80: "clear", 0x81: "DES-OFB", 0x83: "Triple DES", 0x84: "AES-256", 0x85: "AES-128", 0x9F: "DES-XL", 0xAA: "ADP"}


def label(row):
    """What a stored row is called today."""
    known = OBSERVED.get(row.get("sig") or "")
    return known["label"] if known else row.get("title") or ""


def message(sig, title, src=0, tgt=0, to_radio=False, status=None):
    return {"sig": sig, "title": title, "src": src, "tgt": tgt, "to_radio": to_radio, "status": status}


def status(value, src, tgt):
    user, unit = value >> 8, value & 0xFF  # TIA-102.AABC: user status, then unit status
    return message("status", "Status" + (f", unit status {unit}" if unit else ""), src, tgt, True, user)


def describe_tsbk(op, mfid, data, conventional=True, protected=False):
    """data is the 8 bytes between the opcode and the CRC, already known to be good."""
    word, a, b = int.from_bytes(data[:2], "big"), int.from_bytes(data[2:5], "big"), int.from_bytes(data[5:8], "big")
    group = a & 0xFFFF
    maker = MAKERS.get(mfid, f"Maker {mfid:02X}")
    if protected:
        return message("protected", f"Encrypted signaling, opcode {op:02X}")
    if mfid in (0, 1):
        if not conventional or op in TRUNKED_SITE:
            return message("trunked", f"Trunked site message, opcode {op:02X}")
        if op == 0x27:
            return message("emergency", "Emergency alarm", b, group)
        if op in (0x18, 0x19):
            return status(word, b, a)
        if op == 0x1A:
            return message("status", "Status request", b, a, True)
        if op == 0x1C:
            return message("message", f"Short message {word:04X}", b, a, True)
        if op == 0x1F:
            return message("page", "Call alert (page)", b, a, True)
        if op == 0x20:
            return message("ack", "Acknowledged", b, a, True)
        if op == 0x24:  # a command names its target last, an answer names its sender last
            if word & 0x80 and word & 0x7F in FUNCTIONS:
                return message("function", FUNCTIONS[word & 0x7F] + " answered", b, a, True)
            return message("function", FUNCTIONS.get(word, f"Extended function {word:04X}"), a, b, True)
        if op in (0x28, 0x2D):
            return message("affiliation", FROM_RADIO[op], b, group)
        if op in (0x2B, 0x2C, 0x29):
            return message("registration", FROM_RADIO[op], b)
        if op in FROM_RADIO:
            return message("request", FROM_RADIO[op], b)
    elif mfid == 0x90 and conventional:
        if op == 0x0A:
            return message("emergency", "Emergency alarm", b, group)
        if op == 0x00:
            # On a trunked system this opcode adds talkgroups to a Motorola patch (group regroup). That is not what a
            # radio on a conventional channel means by it. This reading comes from observation, not documentation: see
            # OBSERVED. Bytes 5 to 7 are the radio that sent it. Bytes 0 to 4 (seen: 44 00 04 00 02) are not understood,
            # so they stay raw and nothing in them is called a talkgroup. Either direction is accepted.
            return message("talk_permit", OBSERVED["talk_permit"]["label"], b)
        if op == 0x28:
            # XTL and XTS radios set up for DVRS ask for a talk permit tone this way on a conventional repeater. Seen:
            # 00 00 00 00 01, then the radio's ID. The five bytes before the ID are not understood, so nothing in them is named.
            return message("dvrs_register", OBSERVED["dvrs_register"]["label"], b)
    return message("other", f"Unrecognized {maker} signaling, opcode {op:02X}")


def describe_lc(d):
    """Signaling carried inside or right after a voice transmission."""
    op, standard = d[0] & 0x3F, d[0] & 0x40 or d[1] in (0, 1)
    word, a, b = int.from_bytes(d[1:3], "big"), int.from_bytes(d[3:6], "big"), int.from_bytes(d[6:9], "big")
    if d[0] & 0x80:
        return message("protected", "Encrypted link control")
    if not standard:
        if d[1] == 0x90 and op == 0x0A:
            return message("emergency", "Emergency alarm", b, a & 0xFFFF)
        if d[1] == 0x90 and op == 0x0F:  # seen: 10 00 00 F0 or D0, then the radio's ID
            return message("dvrs_grant", OBSERVED["dvrs_grant"]["label"], b)
        if d[1] == 0x90 and op == 0x06:
            return message("location", "Motorola location")
        if d[1] == 0x90 and op in (0x15, 0x17):
            return message("alias", "Motorola talker alias")
        return message("other", f"Unrecognized {MAKERS.get(d[1], f'maker {d[1]:02X}')} link control {op:02X}")
    if d[0] == 0x54:
        return status(word, b, a)
    if d[0] == 0x55:
        return message("message", f"Short message {word:04X}", b, a, True)
    if d[0] == 0x56:
        return message("page", "Call alert (page)", b, a, True)
    if op == 0x00:
        return message("voice", LINK_CONTROL[op] + (", emergency" if d[2] & 0x80 else ""), b, a & 0xFFFF)
    if op == 0x03:
        return message("voice", LINK_CONTROL[op], b, a, True)
    if op in LINK_CONTROL:
        return message("voice", LINK_CONTROL[op])
    return message("other", f"Unrecognized link control {op:02X}")


def describe_pdu(d):
    if len(d) < 12:
        return message("other", "Short data packet")
    fmt, out = d[0] & 0x1F, bool(d[0] & 0x20)
    unit = int.from_bytes(d[3:6], "big")
    sap = d[1] & 0x3F
    at = 12
    if sap == 31 and len(d) > at + 1:  # the service comes after the longer address, and after the encryption header
        sap, at = d[at + 1] & 0x3F, at + 12
    if sap == 1 and len(d) > at + 12 and d[at + 12] & 0x3F in (40, 41):
        sap = 41
    what = "Data response" if fmt == 0x03 else SAP.get(sap, f"Data, service {sap}")
    return message("data", f"{what} packet, {d[6] & 0x7F} blocks, " + ("to radio" if out else "from radio"),
                   0 if out else unit, unit if out else 0, out)


DMR_MAKERS = {0x08: "Hytera", 0x10: "Motorola", 0x68: "Hytera"}


# DMR control blocks (CSBK). The standard ones are from ETSI TS 102 361-2. Motorola does not publish its own (FID 10): these
# opcodes and layouts are the ones several independent open source DMR projects agree on.
def describe_csbk(d):
    op, fid = d[0] & 0x3F, d[1]
    first, last = int.from_bytes(d[4:7], "big"), int.from_bytes(d[7:10], "big")
    if d[0] & 0x40:
        return message("protected", f"Encrypted control block, opcode {op:02X}")
    plain = fid == 0x10 or fid == 0 and not d[2] and not d[3]  # some radios send these under the standard's number
    if op == 0x1F and plain:
        return message("page", "Private alert (call alert)", last, first, True)
    if op == 0x20 and plain:
        return message("ack", "Private alert answered", last, first, True)
    if op == 0x27 and plain:
        return message("emergency", "Emergency alarm", last, first)
    if op == 0x1D and fid == 0x10:  # turns on the other radio's microphone. The sender comes first, as in the commands below
        return message("monitor", OBSERVED["monitor"]["label"], first, last, True)
    if op == 0x24 and fid == 0x10:
        for code, sig in ((0x7E, "enable"), (0x7F, "disable")):
            if d[3] == code:
                return message(sig, OBSERVED[sig]["label"], first, last, True)
            if d[3] == code | 0x80:  # no capture of this yet: a radio check is 00 and its answer 80, so these follow the same pattern
                return message("function", OBSERVED[sig]["label"] + " answered", last, first, True)
        if d[3] == 0x00:  # the radio that asks comes first here, the other way around from an alert
            return message("function", "Radio check", first, last, True)
        if d[3] == 0x80:
            return message("function", "Radio check answered", last, first, True)
        return message("other", f"Motorola radio command, type {d[3]:02X}", first, last, True)
    if fid == 0x10 and op in (0x3A, 0x3B, 0x3E):
        return message("trunked", "Capacity Plus site status")
    if fid == 0:
        if op == 0x04:
            return message("request", "Private call request" if not d[2] & 0x80 else "Private call request, emergency", last, first, True)
        if op == 0x05:
            return message("request", "Private call " + {0x20: "accepted", 0x21: "refused"}.get(d[2], "answered"), last, first, True)
        if op == 0x26:
            return message("ack", "Request refused by the other radio", first, last, True)
        if op == 0x38:
            return message("wake", "Repeater wake-up", last)
        if op == 0x3D:
            return message("preamble", "Announces " + ("data" if d[2] & 0x80 else "a control block"), last, first, not d[2] & 0x40)
        if op in (0x19, 0x1C, 0x28, 0x2A, 0x2E, 0x2F) or 0x30 <= op <= 0x39:
            return message("trunked", f"Trunked site message, opcode {op:02X}")
    maker = DMR_MAKERS.get(fid, "standard" if not fid else f"maker {fid:02X}")
    return message("other", f"Unrecognized {maker} control block, opcode {op:02X}")


def kept(d):
    """What of a data packet goes into the log."""
    return d if d[0] & 0x1F != 3 and d[1] & 0x3F in OPEN_SAP else d[:12]


ESS = re.compile(r"^(HDU|LDU2)\s+ALG ID: 0x([0-9A-F]{2}) KEY ID: 0x([0-9A-F]{4}) MI: 0x([0-9A-F]+)")


def decode(line, conventional=True):
    """One decoder output line to a dict for the signaling log, or None. 'key' is equal for repeats of one message."""
    if m := ESS.match(line):
        alg = int(m[2], 16)
        what = "Encryption: clear" if alg == 0x80 else f"Encryption: {ALG.get(alg, 'algorithm ' + m[2])}, key ID {m[3]}"
        return {**message("crypto", what), "kind": m[1], "op": None, "mfid": None, "crc": True,
                "raw": f"{m[2]} {m[3]} {m[4]}", "key": f"{m[1]} {m[2]} {m[3]}"}
    kind, _, text = line.partition(" ")
    if kind == "CW-CSBK" and re.fullmatch(r"[12] [0-9A-F]{20}", text):
        d = bytes.fromhex(text[2:])
        return {**describe_csbk(d), "kind": "CSBK", "op": d[0] & 0x3F, "mfid": d[1], "crc": True, "raw": text[2:], "key": line, "nac": None,
                "slot": int(text[0])}
    if kind not in ("CW-TSBK", "CW-BADTSBK", "CW-LC", "CW-PDU", "CW-BADPDU"):
        return None
    try:
        d = bytes.fromhex(text)
    except ValueError:
        return None
    crc, kind = "BAD" not in kind, kind[3:].removeprefix("BAD")
    if len(d) != {"TSBK": 12, "LC": 9}.get(kind, len(d)) or len(d) < 9:
        return None
    if not crc:  # damaged on the air: keep the bytes, trust none of them
        m = message("damaged", "Damaged " + {"TSBK": "signaling block", "PDU": "data packet"}[kind] + ", not decoded")
        return {**m, "kind": kind, "op": None, "mfid": None, "crc": False, "raw": (kept(d) if kind == "PDU" else d).hex().upper(), "key": line}
    op, mfid = (d[0] & 0x3F, d[1]) if kind != "PDU" else (d[1] & 0x3F, d[2])
    if kind == "LC" and d[0] & 0x40:
        mfid = 0
    m = describe_tsbk(op, mfid, d[2:10], conventional, bool(d[0] & 0x40)) if kind == "TSBK" else \
        describe_lc(d) if kind == "LC" else describe_pdu(d)
    return {**m, "kind": kind, "op": op, "mfid": mfid, "crc": True, "raw": (kept(d) if kind == "PDU" else d).hex().upper(), "key": line}


MDC_ARG = {(0x2B, 0x00): "Radio disable", (0x2B, 0x0C): "Radio enable", (0x11, 0x8A): "Remote monitor", (0x63, 0x85): "Radio check",
           (0x35, 0x89): "Selective call or page"}


def describe_mdc(m):
    """An MDC-1200 burst. 'ptt' is a plain radio ID. Operations nobody has documented well are shown as numbers."""
    op, arg, unit = m["op"], m["arg"], m["unit"]
    raw = f"{op:02X}{arg:02X}{unit:04X}{m.get('extra', '')}"
    if op == 0x01:
        return {**message("ptt", "MDC radio ID", unit), "raw": raw}
    if op == 0x00:
        return {**message("emergency", "MDC emergency", unit), "raw": raw}
    if op == 0x20:
        return {**message("ack", "MDC emergency acknowledged", 0, unit, True), "raw": raw}
    if op == 0x46:
        return {**message("status", "MDC status", unit, 0, False, arg & 0x0F), "raw": raw}
    if op == 0x47:
        return {**message("message", f"MDC message {arg & 0x0F}", unit), "raw": raw}
    if (op, arg) in MDC_ARG:
        other = int(m["extra"][4:8], 16) if m.get("extra") else 0
        return {**message("function", "MDC " + MDC_ARG[op, arg], other, unit, True), "raw": raw}
    return {**message("other", f"MDC operation {op:02X}, argument {arg:02X}", unit), "raw": raw}
