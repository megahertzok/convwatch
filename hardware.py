"""Finds receivers and says what, if anything, stops them from working."""
import glob, os, re
import mmdvm

RTL_IDS = {"2832", "2838"}


def read(path):
    try:
        with open(path) as f:
            return f.read().strip()
    except OSError:
        return ""


def rtl_dongles(root=None):
    root = root or os.environ.get("CONVWATCH_USB", "/sys/bus/usb/devices")
    found = []
    for d in sorted(glob.glob(root + "/*")):
        if read(d + "/idVendor") != "0bda" or read(d + "/idProduct") not in RTL_IDS:
            continue
        drivers = {os.path.basename(os.path.realpath(x)) for x in glob.glob(d + "/*:*/driver")}
        maker, product, serial = read(d + "/manufacturer"), read(d + "/product"), read(d + "/serial")
        node = "/dev/bus/usb/%03d/%03d" % (int(read(d + "/busnum") or 0), int(read(d + "/devnum") or 0))
        problem = ""
        if any("dvb" in x or "rtl28" in x for x in drivers):
            problem = "Linux loaded its TV driver for this dongle, which blocks radio use."
        elif os.path.exists(node) and not os.access(node, os.R_OK | os.W_OK):
            problem = "ConvWatch has no permission to use this dongle yet."
        found.append({"type": "rtl", "index": len(found), "serial": serial, "problem": problem,
                      "name": " ".join(x for x in (maker, product) if x) or "RTL-SDR"})
    return found


def serial_header():
    """The Pi's GPIO serial port, which MMDVM hats use."""
    model = read("/proc/device-tree/model").rstrip("\0")
    if "Raspberry Pi" not in model:
        return {"pi": False, "model": model, "ready": False}
    console = bool(re.search(r"console=(serial0|ttyAMA0|ttyS0)", read("/proc/cmdline")))
    good = os.path.exists("/dev/ttyAMA0") and os.path.realpath("/dev/serial0") == "/dev/ttyAMA0"
    return {"pi": True, "model": model, "ready": good and not console}


def driver_version(lib="/opt/dsd-neo"):
    return read(lib + "/.rtl-ref")


def passive():
    """Looks only. Never opens a device, so it is safe while the decoder runs."""
    return {"rtl": rtl_dongles(), "ports": mmdvm.ports(), "header": serial_header(), "driver": driver_version()}
