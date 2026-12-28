#!/usr/bin/env python3
"""convwatch: check, fix and administer ConvWatch from the command line."""
import getpass, json, os, shutil, ssl, subprocess, sys, time, urllib.request

SRC = os.path.dirname(os.path.abspath(__file__))
DATA, CONF, ADMIN = "/var/lib/convwatch", "/etc/convwatch", "/var/lib/convwatch-admin"
HELP = """Usage: sudo convwatch <command>

  status            Is everything working? Shows what to do if not
  fix               Repair the install, permissions, driver and web server
  restart           Restart ConvWatch
  logs              Follow the service log (Ctrl-C to stop)
  url               Show the web addresses
  password [user]   Set a password. Without a name: the administrator
  users             List who can sign in
  update            Update from GitHub now
  rollback          Go back to the version before the last update
  driver            Reinstall the RTL-SDR driver
  dongles           List RTL-SDR dongles, and how to tell twins apart
  dongles serial X  Write serial number X to the only dongle plugged in
  tunnel            Optional: set up remote access through Cloudflare
  tunnel off        Turn remote access off
  passkey [user]    Make a one-time link that adds a passkey
  passkeys          List passkeys
  passkeys remove N Remove passkey number N"""


def run(*a, **k):
    return subprocess.run(a, text=True, **k)


def out(*a):
    return run(*a, capture_output=True).stdout.strip()


def as_service(*a, **k):
    return run("runuser", "-u", "convwatch", "--", "python3", "-B", SRC + "/server.py", *a, **k)


def task(name):
    sys.exit(run("bash", SRC + "/install.sh", name).returncode)


def data(name, default):
    try:
        with open(os.path.join(DATA, name)) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def health():
    ctx = ssl._create_unverified_context()  # loopback, and the certificate is our own
    with urllib.request.urlopen("https://127.0.0.1:8443/api/health", context=ctx, timeout=5) as r:
        return json.load(r)


def urls():
    found = [f"https://{ip}:8443" for ip in out("hostname", "-I").split() if ":" not in ip]
    host = data("settings.json", {}).get("public_host")
    if host and run("systemctl", "is-active", "-q", "convwatch-tunnel").returncode == 0:
        found.append(f"https://{host}  (public, passkey or access code)")
    return found


def status():
    bad = 0

    def line(ok, what, text, hint=""):
        nonlocal bad
        bad += not ok
        print(f"{'OK  ' if ok else 'FAIL'}  {what:<12} {text}" + (f"\n      {'':<12} Try: {hint}" if hint and not ok else ""))

    service = out("systemctl", "is-active", "convwatch")
    line(service == "active", "Service", service or "not installed", "sudo convwatch fix")
    try:
        h = health()
        line(True, "Web server", "answering on port 8443")
        if not h["channels"]:
            line(False, "Channels", "none yet", "open Settings, Channels in the web page")
        for c in h["channels"]:
            line(c["decoder"] == "running", "Channel", c["name"] + ": " + ("decoding" if c["decoder"] == "running" else c["decoder"] or "starting")
                 + (f". {c['message']}" if c["message"] else ""), "sudo convwatch logs")
        for t in h["tuners"]:
            if t["stops"] > 1 and not t["error"]:
                print(f"      {'Scanning':<12} {t['stops']} groups" + (f", {t['lap_ms'] / 1000:.2f} s per round" if t["lap_ms"] else ""))
        if h["modem"]:
            print(f"      {'Modem':<12} {h['modem']}")
    except (OSError, ValueError) as e:
        line(False, "Web server", f"no answer on port 8443 ({e})", "sudo convwatch fix")
    sys.path.insert(0, SRC)
    import hardware
    s = data("settings.json", {})
    receivers = s.get("receivers") or [s]
    rtl = sum(r.get("source", "rtl") == "rtl" for r in receivers)
    if rtl:
        d = hardware.rtl_dongles()
        for x in d:
            line(not x["problem"], "RTL-SDR", x["problem"] or x["name"], "sudo convwatch driver")
        if len(d) < rtl:
            line(False, "RTL-SDR", f"{len(d)} found, {rtl} expected", "plug the dongle in, or check its cable")
    for r in receivers:
        if r.get("source") == "mmdvm":
            line(os.path.exists(r.get("modem_port", "")), "Modem port", r.get("modem_port", ""), "check the board's connection")
    people = data("users.json", {}).get("users", [])
    line(bool(people), "Users", f"{len(people)} can sign in" if people else "nobody can sign in yet", "sudo convwatch password")
    free = shutil.disk_usage(DATA).free / 1e9
    line(free > 1.5, "Disk", f"{free:.1f} GB free", "lower the storage limit in Settings")
    if run("systemctl", "is-enabled", "-q", "convwatch-tunnel", stderr=subprocess.DEVNULL).returncode == 0:
        up = run("systemctl", "is-active", "-q", "convwatch-tunnel").returncode == 0
        line(up, "Tunnel", "connected" if up else "not running", "sudo journalctl -u convwatch-tunnel -n 30")
    try:
        print(f"      {'Version':<12} {open(CONF + '/version').read().strip()}")
    except OSError:
        pass
    for u in urls():
        print(f"      {'Open':<12} {u}")
    sys.exit(1 if bad else 0)


def fix():
    code = run("bash", SRC + "/install.sh", "install").returncode
    run("systemctl", "reset-failed", "convwatch", stderr=subprocess.DEVNULL)
    run("systemctl", "restart", "convwatch")
    if code:
        sys.exit("The repair did not finish. The reason is above.")
    for _ in range(20):
        try:
            health()
            break
        except (OSError, ValueError):
            time.sleep(1)
    print()
    status()


def password(args):
    a = getpass.getpass("New password (8 or more characters): ")
    if a != getpass.getpass("Type it again: "):
        sys.exit("Those did not match. Nothing changed.")
    r = as_service("set-password", *args[:1], input=a + "\n", stdout=subprocess.PIPE)
    if r.returncode:
        sys.exit(1)
    print(f"Password set for {r.stdout.strip()}. Their other sessions on the local network are signed out.")


def tunnel(args):
    if args == ["off"]:
        task("tunnel-off")
    print("""You need a domain on Cloudflare.
1. In the Cloudflare dashboard, open Networking, then Tunnels, and create a tunnel.
2. Copy the install command it shows. Paste it here instead of running it.
3. When this finishes, open the tunnel's Routes tab in Cloudflare and add a published application
   for your address. Set the Service URL to http://localhost:8090
""")
    host = input("Public address, such as p25.example.com: ").strip()
    token = getpass.getpass("Tunnel token or install command (hidden): ")
    token = next((w for w in token.replace('"', " ").split() if w.startswith("eyJ")), "")
    if not token:
        sys.exit("That has no tunnel token in it. The token starts with eyJ.")
    if as_service("set", "public_host=" + host).returncode:
        sys.exit(1)
    run("systemctl", "restart", "convwatch")
    fd = os.open(DATA + "/tunnel.token", os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(token + "\n")
    if run("bash", SRC + "/install.sh", "tunnel-on").returncode:
        sys.exit(1)
    print("\nAdd the route in Cloudflare, then run: sudo convwatch passkey")


def rollback():
    print("This returns to the version before the last update, with the settings from that moment.\nCalls, recordings, names and keys are kept.")
    if input("Go back? [y/N] ").strip().lower() in ("y", "yes"):
        task("rollback")


def dongles(args):
    sys.path.insert(0, SRC)
    import hardware
    found = hardware.rtl_dongles()
    if args[:1] == ["serial"]:
        if len(args) != 2 or not args[1].isalnum() or not 3 <= len(args[1]) <= 16:
            sys.exit("Use 3 to 16 letters or digits, such as: sudo convwatch dongles serial 00000002")
        if len(found) != 1:
            sys.exit(f"{len(found)} dongles are plugged in. Leave only the one you want to change, then run this again.")
        run("systemctl", "stop", "convwatch")
        code = run("/opt/dsd-neo/bin/rtl_eeprom", "-s", args[1]).returncode
        run("systemctl", "start", "convwatch")
        if code:
            sys.exit("The serial was not changed. The reason is above.")
        print("\nUnplug it and plug it back in. Then plug in the others and add it under Settings, Receivers.")
        return
    for d in found:
        print(f"{d['index']}. {d['name']}, serial {d['serial'] or 'none'}" + (f"\n   {d['problem']}" if d["problem"] else ""))
    if not found:
        print("Linux sees no RTL-SDR on USB. Try another port, then check: sudo dmesg | tail -20")
    serials = [d["serial"] for d in found]
    if len(set(serials)) < len(serials):
        print("\nSome share a serial number, so they can swap places after a restart. To fix it, leave only one of\n"
              "them plugged in and run: sudo convwatch dongles serial 00000002")


def list_passkeys(args):
    ks = data("passkeys.json", [])
    if args[:1] == ["remove"]:
        if len(args) != 2 or not args[1].isdigit() or not 1 <= int(args[1]) <= len(ks):
            sys.exit("Give a number from: sudo convwatch passkeys")
        as_service("passkey-remove", ks[int(args[1]) - 1]["id"], check=True)
        return print("Removed. That device is signed out.")
    for i, k in enumerate(ks, 1):
        used = time.strftime("%Y-%m-%d %H:%M", time.localtime(k["used"])) if k.get("used") else "never"
        print(f"{i}. {k['name']}, last used {used}")
    if not ks:
        print("No passkeys yet. Add one with: sudo convwatch passkey")


def passkey(args):
    r = as_service("passkey-link", *args[:1], capture_output=True)
    if r.returncode:
        sys.exit(r.stderr.strip())
    print("Open this on the device you want to sign in with. It works once, for 15 minutes:\n\n" + r.stdout.strip())


def main():
    cmd, args = (sys.argv[1] if len(sys.argv) > 1 else "help"), sys.argv[2:]
    commands = {"status": status, "fix": fix, "password": lambda: password(args), "passkey": lambda: passkey(args),
                "users": lambda: as_service("users"), "rollback": rollback,
                "restart": lambda: sys.exit(run("systemctl", "restart", "convwatch").returncode),
                "logs": lambda: run("journalctl", "-u", "convwatch", "-n", "50", "-f", "-o", "cat"),
                "url": lambda: print("\n".join(urls())), "update": lambda: task("update"),
                "driver": lambda: task("rtl-driver"), "dongles": lambda: dongles(args), "tunnel": lambda: tunnel(args),
                "passkeys": lambda: list_passkeys(args)}
    if cmd not in commands:
        print(HELP)
        sys.exit(0 if cmd in ("help", "-h", "--help") else 2)
    if os.geteuid():
        sys.exit(f"Run this with sudo: sudo convwatch {' '.join(sys.argv[1:])}")
    try:
        commands[cmd]()
    except (KeyboardInterrupt, EOFError):
        print()


if __name__ == "__main__":
    main()
