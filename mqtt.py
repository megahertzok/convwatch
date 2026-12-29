"""Publishes what the radio system is doing to an MQTT broker, for Home Assistant and the like.

Off until an administrator enters a broker. Only text goes out: channel state, and the same events alerts carry.
A small MQTT 3.1.1 client is enough here: it connects, publishes and pings, and never subscribes.
"""
import collections, json, re, secrets, select, socket, ssl, struct, threading, time

from core import Bad, P, log, names, number, read_json, settings, write_private

DEFAULTS = {"on": False, "host": "", "port": 1883, "tls": False, "user": "", "password": "", "topic": "convwatch", "discovery": True}
conf = {**DEFAULTS, **{k: v for k, v in read_json(P("mqtt.json"), {}).items() if k in DEFAULTS}}
state = {"ok": False, "error": ""}
events = collections.deque(maxlen=50)
changed = threading.Event()


def event(kind, title, text, facts):
    if conf["on"]:
        events.append({"event": kind, "title": title, "text": text, "time": int(time.time()), **facts})


# ---------------------------------------------------------------- the protocol
def field(s):
    b = s.encode() if isinstance(s, str) else s
    return struct.pack("!H", len(b)) + b


def packet(head, body):
    n, size = len(body), b""
    while True:
        n, byte = n >> 7, n & 127
        size += bytes([byte | (128 if n else 0)])
        if not n:
            return bytes([head]) + size + body


def connect(c):
    """An open, accepted connection. The broker announces "offline" for us if it drops."""
    sock = socket.create_connection((c["host"], c["port"]), 10)
    try:
        if c["tls"]:
            sock = ssl.create_default_context().wrap_socket(sock, server_hostname=c["host"])
        flags = 0x02 | 0x04 | 0x20  # clean session, a last will, kept
        payload = field("convwatch-" + secrets.token_hex(4)) + field(c["topic"] + "/status") + field("offline")
        if c["user"]:
            flags |= 0x80
            payload += field(c["user"])
        if c["user"] and c["password"]:
            flags |= 0x40
            payload += field(c["password"])
        sock.sendall(packet(0x10, field("MQTT") + bytes([4, flags]) + struct.pack("!H", 60) + payload))
        answer = b""
        while len(answer) < 4:
            more = sock.recv(4 - len(answer))
            if not more:
                raise OSError("The broker closed the connection.")
            answer += more
        if answer[0] != 0x20 or answer[3]:
            raise Bad({4: "The broker refused the user name or password.", 5: "The broker does not let this user connect."}.get(answer[3], "The broker refused the connection."))
        return sock
    except BaseException:
        sock.close()
        raise


def publish(sock, topic, value, keep=False):
    data = value if isinstance(value, str) else json.dumps(value)
    sock.sendall(packet(0x31 if keep else 0x30, field(topic) + data.encode()))


# ---------------------------------------------------------------- what is published
def channel_state(c, status, trouble, active):
    s, n = status.get(c["id"]) or {}, names()
    out = {"name": c["name"], "state": "off" if not active(c) else "down" if trouble(c["id"]) else "idle",
           "radio": "", "radio_id": 0, "talkgroup": "", "talkgroup_id": 0, "encrypted": False, "emergency": False}
    calls = s.get("calls") or []
    if calls and out["state"] == "idle":
        a = calls[0]
        kind = "mdc" if a["kind"] == "analog" else "radio"
        to = "radio" if a["kind"] == "private" else "tg"
        out.update(state="talking", radio=n[kind].get(a["src"]) or (str(a["src"]) if a["src"] else ""), radio_id=a["src"],
                   talkgroup=n[to].get(a["tgt"]) or (str(a["tgt"]) if a["tgt"] else ""), talkgroup_id=a["tgt"],
                   encrypted=bool(a["enc"]), emergency=bool(a["emergency"]))
    return out


def discovery(c, chans):
    """Tell Home Assistant what exists, so nothing has to be typed there."""
    base = c["topic"]
    device = {"identifiers": [base], "name": "ConvWatch", "manufacturer": "ConvWatch"}
    for i, name in chans.items():
        yield f"homeassistant/sensor/{base}_channel_{i}/config", {
            "name": name, "unique_id": f"{base}_channel_{i}", "state_topic": f"{base}/channel/{i}", "value_template": "{{ value_json.state }}",
            "json_attributes_topic": f"{base}/channel/{i}", "availability_topic": f"{base}/status", "icon": "mdi:radio-tower", "device": device}
    yield f"homeassistant/binary_sensor/{base}_emergency/config", {
        "name": "Emergency", "unique_id": f"{base}_emergency", "state_topic": f"{base}/emergency", "device_class": "safety",
        "availability_topic": f"{base}/status", "device": device}


def session(c, status, trouble, active, alarms):
    sock = connect(c)
    try:
        state.update(ok=True, error="")
        publish(sock, c["topic"] + "/status", "online", True)
        sent, listed, pinged = {}, set(), time.time()
        while not changed.is_set():
            chans = {x["id"]: x for x in list(settings["channels"])}
            now = {f"{c['topic']}/channel/{i}": channel_state(x, status, trouble, active) for i, x in chans.items()}
            now[c["topic"] + "/emergency"] = "ON" if alarms else "OFF"
            if c["discovery"]:
                now.update(discovery(c, {i: x["name"] for i, x in chans.items()}))
                for gone in listed - set(chans):
                    publish(sock, f"homeassistant/sensor/{c['topic']}_channel_{gone}/config", "", True)
                listed = set(chans)
            for topic, value in now.items():
                if sent.get(topic) != value:
                    publish(sock, topic, value, True)
                    sent[topic] = value
            while events:
                e = events[0]
                publish(sock, f"{c['topic']}/event/{e['event']}", e)
                events.popleft()
            if time.time() - pinged > 25:
                sock.sendall(b"\xc0\x00")
                pinged = time.time()
            while select.select([sock], [], [], 0)[0]:
                if not sock.recv(1024):
                    raise OSError("The broker closed the connection.")
            changed.wait(.5)
        publish(sock, c["topic"] + "/status", "offline", True)
        sock.sendall(b"\xe0\x00")
    finally:
        sock.close()


def explain(e):
    if isinstance(e, Bad):
        return str(e)
    if isinstance(e, ssl.SSLError):
        return "The secure connection failed. Check the port, and that the broker's certificate is one this computer trusts."
    return "No answer from the broker. Check the address and port."


def loop(*sources):
    while True:
        changed.clear()
        if not conf["on"]:
            state.update(ok=False, error="")
            events.clear()
            changed.wait()
            continue
        try:
            session(dict(conf), *sources)
            state["ok"] = False
        except Exception as e:  # a broker restarting must not end the thread
            log("mqtt:", type(e).__name__)
            state.update(ok=False, error=explain(e))
            changed.wait(20)


def start(*sources):
    threading.Thread(target=loop, args=sources, daemon=True).start()


# ---------------------------------------------------------------- the settings page
def shown():
    return {**{k: v for k, v in conf.items() if k != "password"}, "stored": bool(conf["password"]), **state}


def turn_off():
    """Only the switch changes. The broker, user and password stay for when it is turned on again."""
    conf["on"] = False
    write_private(P("mqtt.json"), json.dumps(conf, indent=1))
    state.update(ok=False, error="")
    changed.set()


def save(b):
    if set(b) == {"on"} and not b["on"]:
        return turn_off()
    new = {"on": bool(b.get("on")), "tls": bool(b.get("tls")), "discovery": bool(b.get("discovery")),
           "host": str(b.get("host") or "").strip(), "user": str(b.get("user") or "").strip()[:100],
           "port": number(b.get("port") or 1883, 1, 65535, "Port", int), "topic": str(b.get("topic") or "").strip().strip("/") or "convwatch"}
    typed = str(b.get("password") or "")[:200]
    moved = new["host"] != conf["host"] or new["user"] != conf["user"]  # a saved password is not sent somewhere new
    new["password"] = typed or ("" if moved or not new["user"] else conf["password"])
    if new["host"] and not re.fullmatch(r"[A-Za-z0-9._:-]{1,253}", new["host"]):
        raise Bad("Enter the broker's host name or IP address, without mqtt:// in front.")
    if new["on"] and not new["host"]:
        raise Bad("Enter the broker's address to turn this on.")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", new["topic"]):
        raise Bad("The topic prefix can use letters, digits, - and _.")
    conf.update(new)
    write_private(P("mqtt.json"), json.dumps(conf, indent=1))
    state.update(ok=False, error="")
    changed.set()
