"""Alerts to chat apps, phones and email, and the rules that decide what is worth one.

Messages carry text only, never audio and never keys. Nothing is sent until an administrator adds a destination.
Email goes through Microsoft Graph or the Gmail API with a sign-in that can only send, so there is no mail server to set up.
"""
import base64, bisect, collections, hashlib, json, queue, re, secrets, threading, time, urllib.error, urllib.parse, urllib.request
from email.message import EmailMessage

import mqtt, pager
from core import Bad, P, db, keys, lock, log, names, number, q, read_json, settings, write_private

EVENTS = {
    "emergency": "Emergency calls and alarms", "watchdog": "Encryption watchdog", "unknown": "Unknown radios", "keyword": "Keywords in transcripts",
    "command": "Radio disabled, enabled or monitored remotely",
    "tone": "Paging tones (tone-outs)", "quiet": "A channel has gone silent",
    "trouble": "A channel stops or comes back", "health": "This computer runs low or hot", "action": "Something needs you, such as locked keys", "report": "Weekly summary", "recap": "Recaps by Claude",
}
# name, then the fields a person fills in: (field, label, secret, must match)
KINDS = {
    "discord": ("Discord", [("url", "Webhook URL", True, r"https://(\w+\.)?discord(app)?\.com/api/webhooks/\S+")]),
    "slack": ("Slack", [("url", "Webhook URL", True, r"https://hooks\.slack(-gov)?\.com/\S+")]),
    "teams": ("Microsoft Teams", [("url", "Workflow URL", True, r"https://[^/\s]+\.(logic\.azure\.(com|us)|powerplatform\.(com|us))(:443)?/\S+")]),
    "gchat": ("Google Chat", [("url", "Webhook URL", True, r"https://chat\.googleapis\.com/\S+")]),
    "telegram": ("Telegram", [("token", "Bot token", True, r"\d{5,}:[\w-]{20,}"), ("chat", "Chat ID", False, r"-?\d{3,}|@\w{4,}")]),
    "m365": ("Email with Microsoft 365", [("client", "Application (client) ID", False, r"[0-9a-fA-F-]{36}"),
                                          ("tenant", "Directory (tenant) ID", False, r"[0-9a-fA-F-]{36}"), ("to", "Email addresses", False, r"[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+")]),
    "google": ("Email with Google Workspace", [("client", "Client ID", False, r"[\w.-]+\.apps\.googleusercontent\.com"), ("secret", "Client secret", True, r"[\w-]{10,}"),
                                               ("to", "Email addresses", False, r"[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+")]),
    "ntfy": ("ntfy", [("server", "Server", False, r"https?://[^\s?#]+"), ("topic", "Topic", True, r"[A-Za-z0-9_-]{1,64}"), ("token", "Access token", True, r"\S*")]),
    "pushover": ("Pushover", [("user", "User or group key", True, r"[A-Za-z0-9]{30}"), ("token", "Application token", True, r"[A-Za-z0-9]{30}")]),
    "webhook": ("Webhook", [("url", "Address", True, r"https?://\S+")]),
}
MAIL = ("m365", "google")
HOURLY = 40  # per destination, so a stuck radio cannot get anyone's webhook banned
places = read_json(P("alerts.json"), [])
sent = collections.defaultdict(collections.deque)
for p in places:
    if not p.get("v"):  # from before "action" existed: whoever looks after the computer looks after this
        p["v"] = 2
        if "health" in p["events"] and "action" not in p["events"]:
            p["events"].append("action")
state = {}  # destination id: {"ok": time, "error": str}


def save():
    write_private(P("alerts.json"), json.dumps(places, indent=1))


# ---------------------------------------------------------------- talking to services
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        return None  # a webhook has no business sending us somewhere else


opener = urllib.request.build_opener(NoRedirect)


class Failed(Exception):
    def __init__(self, text, code=0, data=None):
        super().__init__(text)
        self.code, self.data = code, data or {}


def post(url, body=None, form=None, headers=None, get=False, timeout=20):
    data = None if get else json.dumps(body).encode() if form is None else urllib.parse.urlencode(form).encode()
    h = {"Content-Type": "application/json" if form is None else "application/x-www-form-urlencoded", "User-Agent": "ConvWatch", **(headers or {})}
    try:
        with opener.open(urllib.request.Request(url, data, h), timeout=timeout) as r:
            raw = r.read(500_000)
    except urllib.error.HTTPError as e:
        raw = e.read(20_000)
        try:
            d = json.loads(raw)
        except ValueError:
            d = {}
        d = d if isinstance(d, dict) else {}
        why = d.get("error_description") or d.get("description") or d.get("message") or d.get("errors") or d.get("error") or ""
        why = why.get("message", "") if isinstance(why, dict) else why
        raise Failed(f"It answered {e.code}" + (f": {str(why).splitlines()[0][:200]}" if why else "."), e.code, d)
    except (OSError, ValueError) as e:
        raise Failed("No answer. Check this computer's internet connection." if not isinstance(e, ValueError) else "That address does not work.")
    try:
        return json.loads(raw or b"{}")
    except ValueError:
        return {}


# ---------------------------------------------------------------- signing in to mail
MS = "https://login.microsoftonline.com/"
MS_SCOPE = "openid profile offline_access https://graph.microsoft.com/Mail.Send"
GOOGLE_SCOPE = "openid email https://www.googleapis.com/auth/gmail.send"
LANDING = {"m365": "http://localhost", "google": "http://127.0.0.1:8976"}  # nothing listens there: the person copies the address back
waiting, access = {}, {}  # sign-ins in progress; access tokens in memory only


def token_url(p):
    return f"{MS}{p['tenant']}/oauth2/v2.0/token" if p["kind"] == "m365" else "https://oauth2.googleapis.com/token"


def claims(token):
    try:
        part = token.split(".")[1]
        return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))
    except (AttributeError, IndexError, ValueError):
        return {}


def signed_in(p, r):
    if not r.get("refresh_token"):
        raise Bad("The sign-in worked but did not include lasting access. Remove the app's access in your account and try again.")
    c = claims(r.get("id_token"))
    with lock:
        p.update(refresh=r["refresh_token"], account=c.get("email") or c.get("preferred_username") or "your account", renewed=int(time.time()))
        save()
    access[p["id"]] = (r["access_token"], time.time() + int(r.get("expires_in", 3600)) - 120)
    waiting.pop(p["id"], None)
    state.pop(p["id"], None)


def sign_in(p, code):
    """Start: Microsoft gives a short code to type at its site. Google, or a company that blocks those codes, gives an address to copy back."""
    if p["kind"] == "m365" and code:
        r = post(f"{MS}{p['tenant']}/oauth2/v2.0/devicecode", form={"client_id": p["client"], "scope": MS_SCOPE})
        waiting[p["id"]] = {"device": r["device_code"], "until": time.time() + int(r.get("expires_in", 900))}
        return {"code": r["user_code"], "url": r["verification_uri"], "every": max(3, int(r.get("interval", 5)))}
    proof, mark = secrets.token_urlsafe(48), secrets.token_urlsafe(16)
    waiting[p["id"]] = {"proof": proof, "mark": mark, "until": time.time() + 1800}
    ask = {"client_id": p["client"], "response_type": "code", "redirect_uri": LANDING[p["kind"]], "state": mark, "code_challenge_method": "S256",
           "code_challenge": base64.urlsafe_b64encode(hashlib.sha256(proof.encode()).digest()).decode().rstrip("=")}
    if p["kind"] == "m365":
        return {"url": f"{MS}{p['tenant']}/oauth2/v2.0/authorize?" + urllib.parse.urlencode({**ask, "scope": MS_SCOPE, "prompt": "select_account"})}
    return {"url": "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({**ask, "scope": GOOGLE_SCOPE, "access_type": "offline", "prompt": "consent"})}


def sign_in_check(p, address=""):
    """Finish. Returns whether it is done; asking again later is fine while Microsoft waits for the person."""
    w = waiting.get(p["id"])
    if not w or w["until"] < time.time():
        raise Bad("That sign-in ran out of time. Start it again.")
    if "device" in w:
        try:
            r = post(token_url(p), form={"grant_type": "urn:ietf:params:oauth:grant-type:device_code", "client_id": p["client"], "device_code": w["device"]})
        except Failed as e:
            if e.data.get("error") in ("authorization_pending", "slow_down"):
                return False
            waiting.pop(p["id"], None)
            if e.data.get("error") == "invalid_client" or "AADSTS7000218" in str(e):
                raise Bad('Microsoft wants a secret. In the app registration, open Authentication and turn on "Allow public client flows".')
            raise Bad("Microsoft said no. " + str(e))
        signed_in(p, r)
        return True
    a = urllib.parse.parse_qs(urllib.parse.urlsplit(str(address).strip()).query)
    if a.get("error"):
        raise Bad("The sign-in was refused: " + (a.get("error_description") or a["error"])[0][:200])
    if not a.get("code"):
        raise Bad("Copy the whole address from the page that did not load. It starts with " + LANDING[p["kind"]] + ".")
    if a.get("state", [""])[0] != w["mark"]:
        raise Bad("That address belongs to an older sign-in. Start again and copy the new one.")
    form = {"grant_type": "authorization_code", "client_id": p["client"], "code": a["code"][0], "redirect_uri": LANDING[p["kind"]], "code_verifier": w["proof"]}
    if p["kind"] == "google":
        form["client_secret"] = p["secret"]
    try:
        r = post(token_url(p), form=form)
    except Failed as e:
        raise Bad(("Google" if p["kind"] == "google" else "Microsoft") + " said no. " + str(e))
    signed_in(p, r)
    return True


renewing = threading.Lock()


def bearer(p):
    if not p.get("refresh"):
        raise Failed("Sign in first.", 401)
    with renewing:  # Microsoft replaces the refresh token on every use
        token, until = access.get(p["id"], ("", 0))
        if until < time.time():
            form = {"grant_type": "refresh_token", "client_id": p["client"], "refresh_token": p["refresh"]}
            if p["kind"] == "google":
                form["client_secret"] = p["secret"]
            try:
                r = post(token_url(p), form=form)
            except Failed as e:
                if e.data.get("error") in ("invalid_grant", "interaction_required"):
                    raise Failed("The sign-in is no longer valid. Sign in again.", 401)
                raise
            token = r["access_token"]
            access[p["id"]] = (token, time.time() + int(r.get("expires_in", 3600)) - 120)
            with lock:
                p.update(refresh=r.get("refresh_token") or p["refresh"], renewed=int(time.time()))
                save()
    return {"Authorization": "Bearer " + token}


# ---------------------------------------------------------------- sending
COLORS = {"emergency": 0xD93025, "keyword": 0xE8860C, "command": 0xE8860C, "watchdog": 0xE8860C, "unknown": 0xE8860C, "trouble": 0x8A6D00}


def clip(text, most):
    """Pushover and ntfy refuse or repackage a longer message, so end it at a word."""
    return text if len(text.encode()) <= most else text.encode()[:most].decode(errors="ignore").rsplit(" ", 1)[0] + " ... The rest is in ConvWatch."


def deliver(p, m):
    """m: {event, title, text, facts}. Raises Failed."""
    kind, title, text = p["kind"], m["title"], m["text"]
    both = f"{title}\n{text}" if text else title
    if kind == "discord":
        post(p["url"], {"embeds": [{"title": title[:250], "description": text[:4000], "color": COLORS.get(m["event"], 0x2F7D4F)}], "allowed_mentions": {"parse": []}})
    elif kind == "slack":
        safe = lambda s: s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        post(p["url"], {"text": f"*{safe(title)}*\n{safe(text)}"})
    elif kind == "teams":
        lines = [{"type": "TextBlock", "text": title, "weight": "Bolder", "size": "Medium", "wrap": True}] + \
                [{"type": "TextBlock", "text": t, "wrap": True, "spacing": "None"} for t in text.splitlines() if t]
        post(p["url"], {"type": "message", "attachments": [{"contentType": "application/vnd.microsoft.card.adaptive", "content": {
            "$schema": "http://adaptivecards.io/schemas/adaptive-card.json", "type": "AdaptiveCard", "version": "1.4", "body": lines}}]})
    elif kind == "gchat":
        post(p["url"], {"text": both[:4000]})
    elif kind == "telegram":
        post(f"https://api.telegram.org/bot{p['token']}/sendMessage", {"chat_id": p["chat"], "text": both[:4000]})
    elif kind == "ntfy":
        post(p["server"].rstrip("/"), {"topic": p["topic"], "title": title, "message": clip(text or title, 3500), "priority": 5 if m["event"] == "emergency" else 3},
             headers={"Authorization": "Bearer " + p["token"]} if p.get("token") else None)
    elif kind == "pushover":
        post("https://api.pushover.net/1/messages.json", {"token": p["token"], "user": p["user"], "title": title[:250], "message": clip(text or title, 1000),
                                                         "priority": 1 if m["event"] == "emergency" else 0})
    elif kind == "webhook":
        post(p["url"], {"event": m["event"], "title": title, "text": text, "time": int(time.time()), **m["facts"]})
    elif kind == "m365":
        post("https://graph.microsoft.com/v1.0/me/sendMail", {"message": {"subject": title, "body": {"contentType": "Text", "content": text or title},
             "toRecipients": [{"emailAddress": {"address": x}} for x in p["to"]]}, "saveToSentItems": False}, headers=bearer(p))
    elif kind == "google":
        e = EmailMessage()
        e["To"], e["Subject"] = ", ".join(p["to"]), re.sub(r"\s+", " ", title)
        e.set_content(text or title)
        post("https://gmail.googleapis.com/gmail/v1/users/me/messages/send", {"raw": base64.urlsafe_b64encode(e.as_bytes()).decode()}, headers=bearer(p))


def attempt(p, m, waits=(0, 10, 60, 600)):
    for i, wait in enumerate(waits):
        time.sleep(wait)
        if p not in places:
            return
        try:
            deliver(p, m)
            state[p["id"]] = {"ok": int(time.time()), "error": ""}
            return
        except Failed as e:
            state[p["id"]] = {"ok": state.get(p["id"], {}).get("ok"), "error": str(e)}
            if 400 <= e.code < 500 and e.code not in (408, 429):
                return  # asking again will not change the answer
        except Exception as e:  # an odd answer must not end the sender
            log("alert:", type(e).__name__)
            state[p["id"]] = {"ok": state.get(p["id"], {}).get("ok"), "error": "It gave an answer ConvWatch does not understand."}


outbox = queue.Queue()


def send(event, title, text="", chan=None, plain="", **facts):
    """Hand one message to every destination that wants it. Never waits for the network."""
    outbox.put((event, title, text, chan, plain, facts))
    if event not in ("report", "recap"):
        mqtt.event(event, title, text, {k: v for k, v in facts.items() if v not in (None, "") and k not in ("said", "pages")})


def on_time(p, now=None):
    """Whether this destination's days and hours include now. Hours past midnight belong to the day they began."""
    t = time.localtime(now or time.time())
    a, b, day = p.get("from"), p.get("to"), t.tm_wday
    if a is not None and b is not None and a != b:
        if a < b:
            if not a <= t.tm_hour < b:
                return False
        elif t.tm_hour < b:
            day = (day - 1) % 7
        elif t.tm_hour < a:
            return False
    return p.get("days") is None or day in p["days"]


def takes(p, chan, page):
    """Whether a destination is told about one tone pair. Destinations given to the pair itself come first."""
    if page.get("only") is not None:
        return p["id"] in page["only"]
    if "tone" not in p["events"] or (chan and p["chans"] is not None and chan not in p["chans"]):
        return False
    if p.get("tones") is not None:
        return page.get("key") in p["tones"]
    return bool(page.get("named")) or not p.get("named_tones")


def wants_words(p):
    """Whether what was said after the tones may go there."""
    return bool(p["on"] and p.get("tone_words") and not p["short"])


def wants(p, event, chan, facts):
    if event == "tone":
        return p["on"] and any(takes(p, chan, x) for x in facts.get("pages") or [{}]) and on_time(p) and (not facts.get("said") or wants_words(p))
    if not p["on"] or event not in p["events"] or (chan and p["chans"] is not None and chan not in p["chans"]):
        return False
    return event == "emergency" or on_time(p)


def outbox_loop():
    while True:
        event, title, text, chan, plain, facts = outbox.get()
        for p in list(places):
            if not wants(p, event, chan, facts):
                continue
            seen, now = sent[p["id"]], time.time()
            while seen and seen[0] < now - 3600:
                seen.popleft()
            if len(seen) > HOURLY and event != "emergency":
                continue
            seen.append(now)
            m = {"event": event, "title": title, "text": text, "facts": {k: v for k, v in facts.items() if v not in (None, "") and k not in ("said", "pages")}}
            if len(seen) > HOURLY and event != "emergency":
                m = {"event": event, "title": "ConvWatch is pausing alerts here", "text": "Too many in one hour. Emergencies still come through. The rest are in the call log.", "facts": {}}
            elif p["short"] and event != "report":
                m = {"event": event, "title": plain or EVENTS[event], "text": "Open ConvWatch for the details.", "facts": {}}
            threading.Thread(target=attempt, args=(p, m), daemon=True).start()


def renew_loop():
    """A sign-in nobody uses for months runs out, so use it now and then."""
    while True:
        time.sleep(3600)
        for p in [p for p in places if p["kind"] in MAIL and p.get("refresh") and p.get("renewed", 0) < time.time() - 5 * 86400]:
            try:
                access.pop(p["id"], None)
                bearer(p)
            except Failed as e:
                state[p["id"]] = {**state.get(p["id"], {}), "error": str(e)}


# ---------------------------------------------------------------- editing destinations
def shown():
    """For the settings page. Secrets stay here; the page only learns that one is stored."""
    out = []
    for p in places:
        secret = {f for f, _, hide, _ in KINDS[p["kind"]][1] if hide}
        out.append({**{k: ("" if k in secret else v) for k, v in p.items() if k != "refresh"}, "stored": sorted(f for f in secret if p.get(f)),
                    "signed_in": bool(p.get("refresh")), "status": state.get(p["id"], {})})
    return out


def find(pid):
    p = next((p for p in places if p["id"] == str(pid)), None)
    if not p:
        raise Bad("That destination was removed.")
    return p


def save_place(b):
    kind = b.get("kind")
    if kind not in KINDS:
        raise Bad("Choose where alerts should go.")
    title, fields = KINDS[kind]
    old = find(b["id"]) if b.get("id") else None
    new = {"id": old["id"] if old else secrets.token_hex(6), "v": 2, "kind": kind, "name": str(b.get("name", "")).strip()[:40] or title, "on": bool(b.get("on", True)),
           "events": [e for e in EVENTS if e in (b.get("events") or [])], "short": bool(b.get("short")),
           "chans": None if b.get("chans") is None else [int(c) for c in b["chans"] if str(c).isdigit()],
           "named_tones": bool(b.get("named_tones")), "tone_words": bool(b.get("tone_words")),
           "days": None if b.get("days") is None else sorted({int(d) for d in b["days"] if str(d) in "0123456" and str(d)})}
    for k in ("from", "to"):
        new[k] = None if b.get(k) in (None, "") else number(b[k], 0, 23, "Hour", int)
    if (new["from"] is None) != (new["to"] is None):
        raise Bad("Set both hours, or neither.")
    if new["days"] == []:
        raise Bad("Choose at least one day.")
    if new["days"] and len(new["days"]) == 7:
        new["days"] = None
    for f, what, hide, pattern in fields:
        v = str(b.get(f) or "").strip()
        if hide and not v and old:
            v = old.get(f, "")
        if f == "server":
            v = v or "https://ntfy.sh"
        if f == "to":
            v = [x for x in re.split(r"[\s,;]+", v) if x]
            if not v or len(v) > 20 or not all(re.fullmatch(pattern, x) for x in v):
                raise Bad("Enter 1 to 20 email addresses, separated by commas.")
        elif not re.fullmatch(pattern, v):
            raise Bad(f"{what} does not look right for {title}. Copy it again." if v else f"Enter the {what[0].lower() + what[1:] if what[1].islower() else what}.")
        new[f] = v
    if old and kind in MAIL and all(old.get(f) == new.get(f) for f in ("client", "tenant", "secret")):
        new.update({k: old[k] for k in ("refresh", "account", "renewed") if k in old})
    if not new["events"]:
        raise Bad("Choose at least one thing to be told about.")
    listed = {t["key"] for t in tone_list()}
    picked = [k for k in listed if str(k) in {str(x) for x in b["tones"]}] if isinstance(b.get("tones"), list) else None
    if "tone" in new["events"]:
        if picked == []:
            raise Bad("Tick at least one tone pair, or untick Paging tones.")
        new["tones"] = picked
    else:
        new["tones"] = old.get("tones") if old else None  # turned off, not forgotten
    with lock:
        if old:
            places[places.index(old)] = new
        elif len(places) >= 20:
            raise Bad("20 destinations is the most ConvWatch handles.")
        else:
            places.append(new)
        save()
        if picked is not None and "tone" in new["events"]:  # pairs with destinations of their own follow what was ticked here
            for k, t in pairs.items():
                if t.get("to") is not None and (new["id"] in t["to"]) != (int(k) in picked):
                    t["to"] = [x for x in t["to"] if x != new["id"]] + ([new["id"]] if int(k) in picked else [])
            save_pairs()
    access.pop(new["id"], None)
    return new["id"]


def remove_place(pid):
    with lock:
        p = find(pid)
        places.remove(p)
        save()
        for t in pairs.values():  # a pair must not go quiet because its destination is gone
            if t.get("to") and p["id"] in t["to"]:
                t["to"] = [x for x in t["to"] if x != p["id"]] or None
        save_pairs()
    for d in (state, access, waiting, sent):
        d.pop(p["id"], None)


def test(pid):
    p = find(pid)
    try:
        deliver(p, {"event": "test", "title": "ConvWatch test", "text": "If you can read this, alerts work.", "facts": {}})
    except Failed as e:
        state[p["id"]] = {**state.get(p["id"], {}), "error": str(e)}
        raise Bad(str(e))
    state[p["id"]] = {"ok": int(time.time()), "error": ""}


def telegram_chats(token, pid=None):
    """Telegram has no page that shows a chat's ID, so read it from whoever just wrote to the bot."""
    token = str(token or "").strip() or (find(pid).get("token", "") if pid else "")
    if not re.fullmatch(r"\d{5,}:[\w-]{20,}", token):
        raise Bad("Enter the bot token first.")
    try:
        r = post(f"https://api.telegram.org/bot{token}/getUpdates", get=True)
    except Failed as e:
        raise Bad(str(e))
    found = {}
    for u in r.get("result", []):
        c = next((x["chat"] for x in u.values() if isinstance(x, dict) and "chat" in x), None)
        if c:
            found[c["id"]] = c.get("title") or " ".join(x for x in (c.get("first_name"), c.get("last_name")) if x) or c.get("username") or str(c["id"])
    return [{"id": str(k), "name": v} for k, v in found.items()]


# ---------------------------------------------------------------- what each channel and talkgroup should do
WATCH = {"enc": "", "unknown": False, "text": False, "recap": False, "skip": False, "quiet": 0, "clean": False}


def rule(chan, tgt=None):
    """A talkgroup's own rule where it has one, else its channel's."""
    w = settings["watch"].get(str(chan)) or {}
    return {**WATCH, **{k: v for k, v in w.items() if k in WATCH}, **(w.get("tgs", {}).get(str(tgt)) or {} if tgt else {})}


def unlisted():
    """SQL for calls whose radio IDs should not be added to the list of radios. Built from whole numbers only."""
    out = []
    for chan, w in settings["watch"].items():
        own = lambda on: ",".join(str(int(t)) for t, r in w.get("tgs", {}).items() if r.get("skip") is on)
        if w.get("skip"):
            out.append(f"(chan={int(chan)} AND (to_radio OR tgt NOT IN ({own(False)})))")
        elif own(True):
            out.append(f"(chan={int(chan)} AND NOT to_radio AND tgt IN ({own(True)}))")
    return "(" + (" OR ".join(out) or "0") + ")"


def clean_watch(b):
    def one(r, part):
        out = {}
        for k in WATCH:
            if k not in r or part and r[k] is None:
                continue
            if k == "enc":
                if not re.fullmatch(r"|enc|clear|kid:[0-9A-F]{4}", str(r[k])):
                    raise Bad("Unknown encryption rule.")
                out[k] = str(r[k])
            elif k in ("quiet", "clean") and part:
                continue  # for a whole channel only
            elif k == "quiet":
                out[k] = round(number(r[k] or 0, 0, 720, "Hours of silence"), 2)
            else:
                out[k] = bool(r[k])
        return out
    tgs = {}
    for t, r in (b.get("tgs") or {}).items():
        if not str(t).isdigit() or not 0 < int(t) <= 0xFFFFFF:
            raise Bad("A talkgroup ID is a number from 1 to 16777215.")
        if (o := one(r, True)):
            tgs[str(int(t))] = o
    return {**WATCH, **one(b, False), "tgs": tgs}


told = {}


def once(key, seconds):
    now = time.time()
    for k in [k for k, t in told.items() if t < now]:
        del told[k]
    if key in told:
        return False
    told[key] = now + seconds
    return True


FLAGS = {"clear": "Sent in the clear", "encrypted": "Encrypted, should be clear", "key": "Wrong key", "unknown": "Unknown radio", "keyword": "Keyword said"}


def keywords_in(text):
    """Which of the watched words were said. Whole words only, but evac* also finds evacuate, and 10-33 finds 10 33 and 1033."""
    out = []
    for w in settings["keywords"] if text else []:
        like = r"[\W_]+".join("".join(r"\w*" if c == "*" else c if c.isalnum() else r"[\W_]*" for c in part) for part in w.split())
        if re.search(rf"(?<!\w){like}(?!\w)", text, re.I):
            out.append(w)
    return out


# ---------------------------------------------------------------- tone-outs
paged = {}  # channel id: when tones were last heard, which pairs, and whether what was said after them went out


def tone_key(tone):
    a, _, b = tone.partition("/")
    return round(float(a) * 10) * 100000 + round(float(b) * 10) if b else round(float(a) * 10)


# The tones Quick Call II reeds are made for, the same list as in native/tones.c, so a pair typed in matches what the decoder reports.
REEDS = """288.5 296.5 304.7 313.0 321.7 330.5 339.6 349.0 358.6 368.5 378.6 389.0 399.8 410.8 422.1 433.7 445.7 457.9 470.5 483.5
496.8 510.5 524.6 539.0 553.9 569.1 584.8 600.9 617.4 634.5 651.9 669.9 688.3 707.3 726.8 746.8 767.4 788.5 810.2 832.5 855.5 879.0
903.2 928.1 953.7 979.9 1006.9 1034.7 1063.2 1092.4 1122.5 1153.4 1185.2 1217.8 1251.4 1285.8 1321.2 1357.6 1395.0 1433.4 1472.9
1513.5 1555.2 1598.0 1642.0 1687.2 1733.7 1781.5 1830.5 1881.0 1930.2 1989.0 2043.8 2094.5 2155.6 2212.2 2271.7 2334.6 2401.0 2468.2""".split()
REEDS = [float(x) for x in REEDS]
# Pairs entered by hand and where their alerts go: {"349000433": {"to": None for the usual destinations, or a list of destination ids}}
pairs = read_json(P("tones.json"), {})


def save_pairs():
    write_private(P("tones.json"), json.dumps(pairs, indent=1))


def snap(f):
    """The decoder reports the nearest reed, or a whole number when none is near."""
    i = bisect.bisect(REEDS, f)
    best = min(REEDS[max(0, i - 1):i + 1], key=lambda r: abs(r - f))
    return best if abs(best - f) < f * 0.006 else float(round(f))


def tone_of(key):
    """The other way around from tone_key."""
    a, b = divmod(int(key), 100000)
    return f"{a / 10:.1f}/{b / 10:.1f}" if a else f"{b / 10:.1f}"


def nearest(a, b):
    """The pair P25 voice most likely carried. Its voice coder moves tones a little, so a pair from the list goes first."""
    both = lambda t: tuple(float(x) for x in (t + "/0").split("/")[:2])
    known = [both(tone_of(k)) for k in set(names()["tones"]) | {int(k) for k in pairs}]
    again = [both(r["tone"]) for r in q("SELECT DISTINCT tone FROM calls WHERE sig='tones' AND tone!=''")]
    return pager.name((a, b), known, again, REEDS)


def tone_list():
    """Every pair someone named or entered, and every pair heard, newest first."""
    out = {}
    get = lambda k: out.setdefault(k, {"key": k, "tone": tone_of(k), "name": "", "to": None, "heard": 0, "last": None, "chan": None, "rough": False})
    for r in q("SELECT tone,COUNT(*) AS n,MAX(start) AS last,chan,MIN(proto='P25') AS rough FROM calls WHERE sig='tones' AND tone!='' GROUP BY tone"):
        get(tone_key(r["tone"])).update(heard=r["n"], last=r["last"], chan=r["chan"], rough=bool(r["rough"]))
    for k, name in names()["tones"].items():
        get(int(k))["name"] = name
    for k, t in pairs.items():
        get(int(k)).update(to=t.get("to"), saved=True)
    return sorted(out.values(), key=lambda t: (not (t["name"] or t.get("saved")), t["name"].lower(), -(t["last"] or 0)))


def save_tone(b):
    """Name a pair and choose who hears about it. Returns its key."""
    a = snap(number(b.get("a"), 270, 2600, "First tone (Hz)"))
    second = str(b.get("b") or "").strip()
    c = snap(number(second, 270, 2600, "Second tone (Hz)")) if second else None
    if a == c:
        raise Bad("The two tones are the same. Leave the second one blank for a single long tone.")
    key, name = tone_key(f"{a}/{c}" if c else str(a)), re.sub(r"\s+", " ", str(b.get("name") or "")).strip()[:60]
    was = b.get("key")
    known = {t["key"] for t in tone_list() if t["name"] or t.get("saved")}
    if key in known and str(was) != str(key):
        raise Bad("That pair is already in the list. Edit it there.")
    to = b.get("to")
    if to is not None:
        to = [p["id"] for p in places if p["id"] in to] if isinstance(to, list) else []
    with lock:
        if was not in (None, "") and str(was) != str(key):
            remove_tone(was, key)
            old, new = tone_of(int(was)), tone_of(key)  # P25 voice was a step off, so what it brought in is this pair
            q("UPDATE calls SET tone=?, detail=REPLACE(detail,?,?) WHERE sig='tones' AND proto='P25' AND tone=?", new,
              " then ".join(old.split("/")), " then ".join(new.split("/")), old)
        if name:
            q("INSERT OR REPLACE INTO names2 VALUES('tones',?,?)", key, name)
        else:
            q("DELETE FROM names2 WHERE type='tones' AND id=?", key)
        if str(key) not in pairs and len(pairs) >= 500:
            raise Bad("500 pairs is the most ConvWatch handles.")
        pairs[str(key)] = {"to": to}
        save_pairs()
    return key


def swap_pick(key, into=None):
    """A pair was removed or got other frequencies: keep the picks of the destinations right."""
    hit = [p for p in places if key in (p.get("tones") or [])]
    for p in hit:
        p["tones"] = [k for k in p["tones"] if k not in (key, into)] + ([into] if into else [])
    if hit:
        save()


def remove_tone(key, into=None):
    key = number(key, 1, 10 ** 11, "Tone pair", int)
    with lock:
        q("DELETE FROM names2 WHERE type='tones' AND id=?", key)
        if pairs.pop(str(key), None) is not None:
            save_pairs()
        swap_pick(key, into)


def toned(chan, tone, at):
    key = tone_key(tone)
    name, only = names()["tones"].get(key), pairs.get(str(key), {}).get("to")
    label, page, p = name or " then ".join(tone.split("/")) + " Hz", {"key": key, "named": bool(name), "only": only}, paged.get(chan)
    if p and not p["done"] and at - p["at"] <= STACKED:  # several stations paged in a row share what is said after the last one
        p["at"] = at
        if label not in p["pages"]:
            p["pages"][label] = page
    else:
        paged[chan] = {"at": at, "pages": {label: page}, "done": False}
    if not once(("tone", chan, tone), 60):
        return
    where = next((c["name"] for c in settings["channels"] if c["id"] == chan), "")
    send("tone", f"Tone-out: {label}", ", ".join(x for x in (where, time.strftime("%b %-d %H:%M:%S", time.localtime(at))) if x), chan,
         "Paging tones were heard", tone=tone, name=name, channel=where, pages=[page])


STACKED = 12  # seconds from the end of one page to the end of the next
NEXT = 5      # seconds in which the next transmission has to start to belong to the tones


def after_tones(chan):
    """The calls that may hold what was said after a page, best first: the page's own, where the voice went on after the
    tones, then the next one, if it started soon enough. Start times are whole seconds."""
    p = paged.get(chan)
    if not p or p["done"] or time.time() > p["at"] + 1800:
        return []
    rows = q("""SELECT c.id,c.start,c.end,c.wav,t.call_id AS queued,clear(t.text) AS text FROM calls c LEFT JOIN texts t ON t.call_id=c.id WHERE c.chan=? AND c.start BETWEEN ? AND ?
                AND NOT c.to_radio AND c.kind NOT IN ('signal','data','control') ORDER BY c.start,c.id""", chan, int(p["at"]) - 30, int(p["at"]) + NEXT)
    own, later = [r for r in rows if r["start"] < p["at"] - 2], [r for r in rows if r["start"] >= p["at"] - 2]
    return [r for r in own[-1:] if (r["end"] or 0) >= p["at"] + 1] + later[:1]


def needs_text(r):
    """Whether a call has to be written down for a destination that wants the words after a page, also where transcripts are off."""
    if not any(x["id"] == r["id"] for x in after_tones(r["chan"])):
        return False
    pages = list(paged[r["chan"]]["pages"].values())
    return any(wants_words(d) and any(takes(d, r["chan"], x) for x in pages) for d in places)


def tell_words(chan):
    """The second alert of a page: the words of the transmission that followed the tones."""
    for r in after_tones(chan):
        if r["queued"] and r["text"] is None:
            return  # still being written
        if r["text"]:
            p = paged[chan]
            p["done"] = True
            send("tone", f"After the {' and '.join(p['pages'])} tones", r["text"], chan, "Paging tones were heard", said=True, pages=list(p["pages"].values()))
            return


def check_call(uid):
    """Compare a call with its rules. Called again as more about the call becomes known, so it only acts on what is new."""
    r = next(iter(q("SELECT id,start,src,tgt,to_radio,kind,enc,alg,kid,proto,chan,wav,flags FROM calls WHERE uid=?", uid)), None)
    if not r or r["kind"] in ("signal", "data", "control"):
        return
    want, had, flags = rule(r["chan"], None if r["to_radio"] else r["tgt"]), set((r["flags"] or "").split(",")) - {""}, set()
    analog = r["proto"] == "Analog"
    if want["enc"] and not analog:
        # "In the clear" needs a recording: a short or weak encrypted call can end before its encryption was known.
        if want["enc"] != "clear" and not r["enc"] and r["wav"]:
            flags.add("clear")
        if want["enc"] == "clear" and r["enc"]:
            flags.add("encrypted")
        if want["enc"].startswith("kid:") and r["enc"] and r["kid"] is not None and f"{r['kid']:04X}" != want["enc"][4:]:
            flags.add("key")
    if want["unknown"] and r["src"] and r["src"] not in names()["mdc" if analog else "radio"]:
        flags.add("unknown")
    text = next((x["text"] for x in q("SELECT clear(text) AS text FROM texts WHERE call_id=?", r["id"])), None)
    if text is not None:
        tell_words(r["chan"])
    said = keywords_in(text)
    if said:
        flags.add("keyword")
    if flags == had:
        return
    q("UPDATE calls SET flags=? WHERE id=?", ",".join(sorted(flags)), r["id"])
    who = describe(r)
    for f in flags - had:
        if r["start"] < time.time() - 3600:
            continue  # an old call that was only now transcribed is not news, and must not hold back one that is
        if f == "keyword":  # the word goes out, the rest of what was said does not
            new = [w for w in said if once(("keyword", r["chan"], w), 120)]
            if new:
                send("keyword", f"{who['radio']} said {', '.join(new)}", who["line"], r["chan"], "A keyword was said", keywords=new, **who["facts"])
        elif f == "unknown":
            if once(("unknown", r["chan"], r["src"]), 12 * 3600):
                send("unknown", f"Unknown radio {who['radio']}", who["line"], r["chan"], "Unknown radio heard", **who["facts"])
        elif once((f, r["chan"], r["tgt"], r["src"]), 900):
            key = keys.get(f"{r['kid'] or 0:04X}", {}).get("label") or f"key {r['kid'] or 0:04X}"
            title = {"clear": f"{who['radio']} is transmitting in the clear", "encrypted": f"{who['radio']} is encrypted where it should be clear",
                     "key": f"{who['radio']} is using the wrong key"}[f]
            send("watchdog", title, who["line"] + (f"\nHeard with {key}." if f == "key" else ""), r["chan"], "Encryption watchdog", problem=f, **who["facts"])


def describe(r):
    n, analog = names(), r["proto"] == "Analog"
    show = lambda t, i: n[t].get(i) or (f"{i:04X}" if t == "mdc" else str(i))
    radio = show("mdc" if analog else "radio", r["src"]) if r["src"] else "A radio with no ID"
    to = show("radio" if r["to_radio"] else "tg", r["tgt"]) if r["tgt"] else ""
    chan = next((c["name"] for c in settings["channels"] if c["id"] == r["chan"]), "")
    line = ", ".join(x for x in (to, chan, time.strftime("%b %-d %H:%M", time.localtime(r["start"]))) if x)
    if settings["public_host"]:
        line += f"\nhttps://{settings['public_host']}"
    return {"radio": radio, "line": line, "facts": {"radio": radio, "radio_id": r["src"], "talkgroup": to, "talkgroup_id": r["tgt"], "channel": chan}}


def named(kind, ids):
    """Someone gave these radios a name, so they are not unknown any more."""
    if kind not in ("radio", "mdc") or not ids:
        return
    op = "=" if kind == "mdc" else "!="
    with lock:
        for i in ids:
            db.execute(f"UPDATE calls SET flags=TRIM(REPLACE(','||flags||',', ',unknown,', ','),',') WHERE src=? AND proto{op}'Analog' AND flags LIKE '%unknown%'", (i,))


def emergency(chan, src, tgt, at, voice, kind):
    r = {"src": src, "tgt": tgt, "to_radio": False, "proto": "Analog" if kind == "mdc" else "P25", "chan": chan, "start": at}
    if once(("emergency", chan, src, voice), 300):
        w = describe(r)
        send("emergency", f"EMERGENCY from {w['radio']}", w["line"] + ("\nVoice call." if voice else "\nAlarm button, no voice."), chan, "EMERGENCY on a monitored channel", **w["facts"])


def command(chan, sig, title, src, tgt, at, proto):
    w = describe({"src": src, "tgt": tgt, "to_radio": True, "proto": proto, "chan": chan, "start": at})
    if once((sig, chan, src, tgt), 60):
        send("command", f"{title}: {w['radio']} to {w['facts']['talkgroup']}", w["line"], chan, "Remote radio command", command=sig, radio=w["radio"], radio_id=src,
             target=w["facts"]["talkgroup"], target_id=tgt, channel=w["facts"]["channel"])


armed, silent = {}, {}  # channel id: since when silence counts, and since when it has been reported


def check_quiet(i, name, healthy, now=None):
    """Dead air: nothing at all heard on a channel for the hours its rule allows. Time off or broken does not count."""
    now = now or time.time()
    hours = rule(i)["quiet"]
    if not hours or not healthy:
        armed.pop(i, None), silent.pop(i, None)
        return
    armed.setdefault(i, now)
    last = max(q("SELECT MAX(start) AS t FROM calls WHERE chan=?", i)[0]["t"] or 0, q("SELECT MAX(at) AS t FROM frames WHERE chan=?", i)[0]["t"] or 0)
    span = f"{round(hours * 60)} minutes" if hours < 2 else f"{hours:g} hours"
    if i in silent:
        if last > silent[i]:
            silent.pop(i)
            send("quiet", f"{name} is heard again", "Traffic is back.", i, "A quiet channel is heard again", channel=name)
    elif now - max(last, armed[i]) > hours * 3600:
        silent[i] = now
        send("quiet", f"{name} has been silent for {span}", "The receiver is running but nothing has been heard. Check the repeater and the antenna.",
             i, "A channel has gone silent", channel=name)


def trouble_loop(status, active):
    """A channel counts as down after two minutes, so restarts and settings changes stay quiet."""
    since, down = {}, set()
    while True:
        time.sleep(10)
        with lock:
            chans = {c["id"]: c["name"] for c in settings["channels"] if active(c)}
        for i in list(since):
            if i not in chans:
                since.pop(i), down.discard(i)
        for i, name in chans.items():
            s = status(i)
            try:
                check_quiet(i, name, not s)
            except Exception as e:
                log("quiet:", repr(e))
            if not s:
                since.pop(i, None)
                if i in down:
                    down.discard(i)
                    send("trouble", f"{name} is back", "Monitoring works again.", i, "A channel is back", channel=name)
            elif time.time() - since.setdefault(i, time.time()) > 120 and i not in down:
                down.add(i)
                send("trouble", f"{name} stopped", s, i, "A channel stopped", channel=name)


def start(status, active):
    for fn, a in ((outbox_loop, ()), (renew_loop, ()), (trouble_loop, (status, active))):
        threading.Thread(target=fn, args=a, daemon=True).start()
