#!/usr/bin/env bash
# ConvWatch installer and root helper.
#   sudo ./install.sh              install, or repair an existing install
#   sudo ./install.sh <task>       check | update | rollback | nightly | rtl-driver | serial-setup | tunnel-on | tunnel-off | tunnel-forget | reboot
# The web service has no root rights. It asks for one of these fixed tasks by writing its name to
# /var/lib/convwatch/admin.request, which systemd passes to "install.sh requested".
set -euo pipefail
if [ -z "${CW_UTF8:-}" ]; then # asked before the language is changed below
  if [ "$(locale charmap 2>/dev/null)" = UTF-8 ]; then export CW_UTF8=1; else export CW_UTF8=0; fi
fi
export DEBIAN_FRONTEND=noninteractive LC_ALL=C
HOME_DIR=/opt/convwatch SRC=$HOME_DIR/repo BACKUP=/var/lib/convwatch-backup DATA=/var/lib/convwatch ADMIN=/var/lib/convwatch-admin CONF=/etc/convwatch
DSD=/opt/dsd-neo BUILD=/var/cache/convwatch-build
DSD_URL=https://github.com/arancormonk/dsd-neo DSD_REF=13b014fbd62c0a6e4a2d26e888c085f89e3a7bea
RTL_URL=https://github.com/osmocom/rtl-sdr RTL_REF=797f8143266d983c56d8f35d2d442527529dd8a5 # v2.0.3
HERE=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)

say() { printf '\n== %s\n' "$*"; }
mark() { if [ -n "${CW_PROGRESS:-}" ]; then echo "@@$*"; fi; } # read by progress.py
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
[ "$(id -u)" = 0 ] || die "Run this with sudo."

status() { # state action message
  python3 - "$ADMIN" "$CONF" "$@" <<'PY'
import json, os, subprocess, sys, time
folder, conf, state, action, message = sys.argv[1:6]
p = os.path.join(folder, "status.json")
try: d = json.load(open(p))
except (OSError, ValueError): d = {}
d.update(state=state, action=action, message=message, time=int(time.time()))
if action in ("update", "install", "check") and state == "done": d["checked"] = d["time"]
if action in ("update", "install", "rollback") and state == "done": d["behind"] = 0
behind = os.path.join(folder, "behind")
if action == "check" and state == "done" and os.path.exists(behind): d["behind"] = int(open(behind).read() or 0)
d["reboot"] = os.path.exists("/run/convwatch-reboot")  # /run empties itself at every boot
try: d["version"] = open(os.path.join(conf, "version")).read().strip()
except OSError: pass
on = subprocess.run(["systemctl", "is-enabled", "-q", "convwatch-tunnel"], stderr=subprocess.DEVNULL).returncode == 0
up = subprocess.run(["systemctl", "is-active", "-q", "convwatch-tunnel"]).returncode == 0
d["tunnel"] = "on" if on and up else "down" if on else "off"
d["tunnel_saved"] = os.path.exists(os.path.join(conf, "tunnel.token"))
open(p + ".tmp", "w").write(json.dumps(d)); os.chmod(p + ".tmp", 0o644); os.replace(p + ".tmp", p)
PY
}

release() { sed -n 's/^## \([^ ]*\).*/\1/p' "$SRC/CHANGELOG.md" 2>/dev/null | head -1 || true; }

keep_log() { # began before message: files the finished log away, so the next task does not wipe it and the web page can show it later.
  install -d -m 755 $ADMIN/logs
  python3 - "$ADMIN" "$1" "$2" "$(release)" "$3" <<'PY' || true
import glob, json, os, re, sys, time
folder, began, before, after, message = sys.argv[1:6]
try: s = json.load(open(os.path.join(folder, "status.json")))
except (OSError, ValueError): s = {}
text = open(os.path.join(folder, "log.txt"), errors="replace").read()
if len(text) > 200_000: text = "(The beginning was left out.)\n" + text[-200_000:]
small = lambda d: d.get("state") == "done" and (d.get("action") == "check" or d.get("action") == "update" and "Already up to date." in d.get("text", ""))
if not before:  # the status may be about something later by now, such as the last start of the computer
    try: g = json.load(open(os.path.join(folder, "progress.json")))
    except (OSError, ValueError): g = {}
    if g.get("action"): s = {"action": g["action"], "state": "stopped" if not g.get("done") else "failed" if "ERROR: " in text else "done"}
began = int(began) if began.isdigit() else int(os.path.getmtime(os.path.join(folder, "log.txt")))
p = os.path.join(folder, "logs", f"{began}.json")
d = {"action": s.get("action"), "state": os.environ.get("STATE") or ("stopped" if s.get("state") == "running" else s.get("state")), "began": began, "ended": int(time.time()) if before else None,
     "before": before, "after": after if before else "", "message": message or s.get("message", ""), "text": text}
with open(p + ".tmp", "w") as f: json.dump(d, f)
os.chmod(p + ".tmp", 0o644); os.replace(p + ".tmp", p)
# The last 12 that did something, and the last 3 that only looked.
kept = [0, 0]
for p in sorted(glob.glob(os.path.join(folder, "logs", "*.json")), key=lambda p: int(re.sub(r"\D", "", os.path.basename(p)) or 0), reverse=True):
    try: k = small(json.load(open(p)))
    except (OSError, ValueError): k = True
    kept[k] += 1
    if kept[k] > (3 if k else 12): os.remove(p)
PY
}

keep_leftover() { # A log that nobody filed away: from before logs were kept, or from a task the power cut short.
  if [ -s $ADMIN/log.txt ] && [ -z "$(find $ADMIN/logs -name '*.json' -newer $ADMIN/log.txt 2>/dev/null | head -1)" ]; then keep_log "" "" ""; fi
}

offer_rollback() { # Tells the web page which version "Go back" leads to. It cannot read the backups itself.
  local from was
  from=$(ls -1d $BACKUP/*/ 2>/dev/null | tail -1) || true
  was=$(cat "$from/commit" 2>/dev/null) || true
  if [ -n "$was" ] && git -C $SRC cat-file -e "$was" 2>/dev/null; then
    git -C $SRC show "$was:CHANGELOG.md" 2>/dev/null | sed -n 's/^## \([^ ]*\).*/\1/p' | head -1 > $ADMIN/rollback.tmp || true
    git -C $SRC log -1 --date=short --format='%cd (%h)' "$was" >> $ADMIN/rollback.tmp
    basename "$from" >> $ADMIN/rollback.tmp
    chmod 644 $ADMIN/rollback.tmp; mv -f $ADMIN/rollback.tmp $ADMIN/rollback
  else rm -f $ADMIN/rollback; fi
}

packages() { # Only what is needed to run. Compilers come later, and only if this computer has to compile.
  mark step packages
  say "Installing system packages"
  if command -v dnf >/dev/null; then
    # Small CentOS installs come with curl-minimal, which is enough and refuses to sit next to the full one.
    dnf install -y -q git ca-certificates openssl python3 python3-cryptography usbutils util-linux hostname tar xz \
      libusb1 libsndfile pulseaudio-libs expat openssl-libs ncurses-libs $(command -v curl >/dev/null || echo curl)
    [ -e /usr/lib64/libcrypto.so.3 ] || dnf install -y -q 'libcrypto.so.3()(64bit)' || true # newer Fedora has version 4 by default
    return 0
  fi
  command -v apt-get >/dev/null || die "This installer supports Debian, Raspberry Pi OS, Ubuntu, Fedora and the CentOS family."
  apt-get update -q
  apt-get install -y -q git ca-certificates curl openssl python3 python3-cryptography usbutils xz-utils \
    libusb-1.0-0 libsndfile1 libpulse0 libcurl4 libexpat1 libssl3 libncursesw6
}

build_packages() {
  if command -v dnf >/dev/null; then
    # CentOS Stream, Rocky, Alma and RHEL keep the SDR libraries in EPEL and CRB.
    if ! grep -qi fedora /etc/os-release || grep -q '^ID_LIKE' /etc/os-release; then
      dnf install -y -q epel-release dnf-plugins-core || true
      dnf config-manager --set-enabled crb || true
    fi
    dnf install -y -q gcc gcc-c++ make cmake pkgconf-pkg-config libusb1-devel
  else
    apt-get install -y -q build-essential cmake pkg-config libusb-1.0-0-dev
  fi
}

fetch() { # url ref dir
  mkdir -p "$3" && git -C "$3" init -q
  git -C "$3" fetch -q --depth 1 "$1" "$2" && git -C "$3" checkout -q -f FETCH_HEAD
}

jobs() { # Compiling needs about 1 GB of memory per job; a small Pi runs out with one job per core.
  local mb cores
  mb=$(awk '/MemAvailable/{print int($2/1024)}' /proc/meminfo) cores=$(nproc)
  local n=$((mb / 900)); [ "$n" -lt 1 ] && n=1; [ "$n" -gt "$cores" ] && n=$cores; echo "$n"
}

rtl_build() {
  if [ "$(cat $DSD/.rtl-ref 2>/dev/null)" != 2.0.3 ]; then
    mark step driver
    say "Building the RTL-SDR driver"
    rm -rf $BUILD/rtl-sdr && fetch $RTL_URL $RTL_REF $BUILD/rtl-sdr
    cmake -S $BUILD/rtl-sdr -B $BUILD/rtl-sdr/build -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX=$DSD \
      -DCMAKE_INSTALL_LIBDIR=lib -DCMAKE_INSTALL_RPATH=$DSD/lib -DCMAKE_POLICY_VERSION_MINIMUM=3.5 -DDETACH_KERNEL_DRIVER=ON >/dev/null
    cmake --build $BUILD/rtl-sdr/build -j "$(jobs)" >/dev/null
    cmake --install $BUILD/rtl-sdr/build >/dev/null
    echo 2.0.3 > $DSD/.rtl-ref
  fi
}

usb_rules() {
  mkdir -p /etc/modprobe.d /etc/udev/rules.d
  # Linux claims these dongles as TV tuners unless its driver is blocked.
  { printf 'blacklist %s\n' dvb_usb_rtl28xxu rtl2832_sdr rtl2832 rtl2830
    echo 'install dvb_usb_rtl28xxu /bin/false'; } > /etc/modprobe.d/convwatch-rtl.conf
  for id in 2832 2838; do
    echo "SUBSYSTEM==\"usb\", ATTR{idVendor}==\"0bda\", ATTR{idProduct}==\"$id\", MODE=\"0660\", GROUP=\"plugdev\""
  done > /etc/udev/rules.d/60-convwatch.rules
  udevadm control --reload 2>/dev/null || true
  release_dongle
  udevadm trigger --subsystem-match=usb 2>/dev/null || true
}

TV=${CONVWATCH_TV_DRIVER:-/sys/bus/usb/drivers/dvb_usb_rtl28xxu}
tv_holds() { compgen -G "$TV/*:*" >/dev/null; }

release_dongle() { # Blocking the TV driver only helps at the next boot. This takes the dongle back from it now.
  [ -d "$TV" ] || return 0
  local i why
  for i in "$TV"/*:*; do
    [ -e "$i" ] || continue
    echo "Taking USB device ${i##*/} back from the TV driver"
    echo "${i##*/}" > "$TV/unbind" || true
  done
  sleep "${CONVWATCH_SETTLE:-1}"
  if why=$(modprobe -r dvb_usb_rtl28xxu 2>&1); then
    echo "TV driver unloaded."
  else
    echo "The TV driver is still loaded: ${why:-no reason given}"
    touch /run/convwatch-reboot
  fi
  if tv_holds; then echo "The TV driver still holds the dongle. Restart this computer to finish."; touch /run/convwatch-reboot; fi
}

decoder_ref() { echo "$DSD_REF/2.0.3/$(sha256sum "$HERE/decoder/signaling.patch" | cut -c1-12)"; }
native_ref() { echo "$(cat "$HERE"/native/*.c | sha256sum | cut -c1-12)/2.0.3"; }

decoder() {
  local want; want=$(decoder_ref)
  [ "$(cat $DSD/.ref 2>/dev/null)" = "$want" ] && return 0
  mark step decoder
  say "Building the DSD-neo decoder (this is the slow part)"
  # The build folder is kept, so the next small change compiles a few files instead of all of them.
  if [ "$(git -C $BUILD/dsd-neo rev-parse HEAD 2>/dev/null)" = "$DSD_REF" ]; then git -C $BUILD/dsd-neo checkout -q -f .
  else rm -rf $BUILD/dsd-neo && fetch $DSD_URL $DSD_REF $BUILD/dsd-neo; fi
  git -C $BUILD/dsd-neo apply "$HERE/decoder/signaling.patch"
  # Skipped: receivers ConvWatch does not use, and tests. When this computer compiles for itself, also whole-program
  # optimization, which doubles the time and memory. A shared build keeps that, but must not be tuned to one processor.
  local flags="-DDSD_ENABLE_LTO=OFF" mbe="-DMBELIB_BUILD_TESTS=OFF -DMBELIB_BUILD_EXAMPLES=OFF"
  if [ -n "${CW_BUNDLE:-}" ]; then flags="-DDSD_ENABLE_LTO=ON -DDSD_ENABLE_NATIVE=OFF"; mbe+=" -DMBELIB_ENABLE_NATIVE=OFF"; fi
  sed -i -e "s/-DDSD_ENABLE_LTO=ON/$flags/" -e 's/-DDSD_ENABLE_SOAPYSDR=ON -DDSD_REQUIRE_SOAPYSDR=OFF/-DDSD_ENABLE_SOAPYSDR=OFF -DDSD_ENABLE_AIRSPY=OFF/' \
    -e "s/^    -DBUILD_SHARED_LIBS=ON /    $mbe &/" $BUILD/dsd-neo/tools/install_linux.sh
  (cd $BUILD/dsd-neo && DSD_NEO_BUILD_JOBS=$(jobs) PKG_CONFIG_PATH=$DSD/lib/pkgconfig \
    tools/install_linux.sh --yes --prefix $DSD --deps-prefix $DSD --codec2 off)
  $DSD/bin/dsd-neo -h >/dev/null || die "The decoder was built but does not run."
  echo "$want" > $DSD/.ref
}

native() { # Our own two small programs: several channels on one dongle, and analog signaling.
  local want; want=$(native_ref)
  [ "$(cat $HOME_DIR/bin/.ref 2>/dev/null)" = "$want" ] && return 0
  mark step native
  say "Building the scanner and tone decoder"
  mkdir -p $HOME_DIR/bin
  gcc -O3 -ffast-math -I$DSD/include "$HERE/native/tuner.c" -o $HOME_DIR/bin/cwtuner -L$DSD/lib -Wl,-rpath,$DSD/lib -lrtlsdr -lm -lpthread
  gcc -O3 -ffast-math "$HERE/native/tones.c" -o $HOME_DIR/bin/cwtones -lm
  echo "$want" > $HOME_DIR/bin/.ref
}

bundle_ref() { echo "1 $(decoder_ref) $(native_ref)" | sha256sum | cut -c1-12; }

have_all() {
  [ "$(cat $DSD/.rtl-ref 2>/dev/null)" = 2.0.3 ] && [ "$(cat $DSD/.ref 2>/dev/null)" = "$(decoder_ref)" ] \
    && [ "$(cat $HOME_DIR/bin/.ref 2>/dev/null)" = "$(native_ref)" ]
}

bundle_info() { # "file sha256 bytes url" of the copy GitHub compiled for this source and processor, or nothing
  [ -z "${CONVWATCH_COMPILE:-}" ] && [ -f "$HERE/decoder/prebuilt.json" ] || return 0
  python3 - "$HERE/decoder/prebuilt.json" "$(bundle_ref)" "$(uname -m)" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
b = d["files"].get(sys.argv[3])
if d["ref"] == sys.argv[2] and b:
    print(b["name"], b["sha256"], b["bytes"], f"{d['url']}/{b['name']}")
PY
}

prebuilt() { # Download the compiled decoder. Any problem returns 1, and the caller compiles instead.
  local name sum bytes url new=$HOME_DIR/new f pid
  read -r name sum bytes url < <(bundle_info) || return 1
  [ -n "$url" ] || return 1
  mark step download
  say "Downloading the decoder that GitHub compiled"
  rm -rf $new; mkdir -p $new; f=$new/$name
  curl -fsSL --retry 3 --connect-timeout 20 -o "$f" "${CONVWATCH_BUNDLE_URL:-$url}" & pid=$!
  while kill -0 $pid 2>/dev/null; do mark count "$(stat -c %s "$f" 2>/dev/null || echo 0)" "$bytes"; sleep 0.5; done
  wait $pid || { echo "The download failed."; rm -rf $new; return 1; }
  # The checksum comes with the source code, so a file swapped on the release page is refused.
  echo "$sum  $f" | sha256sum -c --quiet || { echo "The download does not match its checksum."; rm -rf $new; return 1; }
  tar -xJf "$f" -C $new --no-same-owner || { rm -rf $new; return 1; }
  if ! LD_LIBRARY_PATH=$new/dsd-neo/lib $new/dsd-neo/bin/dsd-neo -h >/dev/null; then
    echo "The downloaded decoder does not run on this system."; rm -rf $new; return 1
  fi
  rm -rf $DSD.old $HOME_DIR/bin.old
  [ ! -d $DSD ] || mv $DSD $DSD.old
  mv $new/dsd-neo $DSD
  [ ! -d $HOME_DIR/bin ] || mv $HOME_DIR/bin $HOME_DIR/bin.old
  mv $new/bin $HOME_DIR/bin
  rm -rf $new $DSD.old $HOME_DIR/bin.old
  have_all || return 1
  echo "Decoder installed, checksum verified."
}

compile() {
  echo "Compiling on this computer instead."
  local steps="" # a failed download adds steps nobody planned for
  [ "$(cat $DSD/.rtl-ref 2>/dev/null)" = 2.0.3 ] || steps+=" driver"
  [ "$(cat $DSD/.ref 2>/dev/null)" = "$(decoder_ref)" ] || steps+=" decoder"
  [ "$(cat $HOME_DIR/bin/.ref 2>/dev/null)" = "$(native_ref)" ] || steps+=" native"
  mark before service "$steps"
  build_packages; rtl_build; decoder; native
}

bundle() { # For GitHub Actions: compile a copy that runs on any computer of this type. bundle <folder>
  local out=$1 arch; arch=$(uname -m)
  export CW_BUNDLE=1
  packages; build_packages; rm -rf $DSD $HOME_DIR/bin $BUILD; rtl_build; decoder; native
  have_all || die "The build is incomplete."
  mkdir -p "$out" $BUILD/pack
  cp -a $DSD $BUILD/pack/dsd-neo; cp -a $HOME_DIR/bin $BUILD/pack/bin
  rm -rf $BUILD/pack/dsd-neo/lib/*.a $BUILD/pack/dsd-neo/lib/cmake $BUILD/pack/dsd-neo/lib/pkgconfig
  for f in $BUILD/pack/dsd-neo/bin/rtl_*; do case $f in *rtl_eeprom|*rtl_test) ;; *) rm -f $f ;; esac; done
  strip --strip-unneeded $BUILD/pack/dsd-neo/bin/* $BUILD/pack/dsd-neo/lib/*.so.*.* $BUILD/pack/bin/cw* 2>/dev/null || true
  cp $BUILD/rtl-sdr/COPYING $BUILD/pack/dsd-neo/share/doc/rtl-sdr-COPYING
  printf 'Compiled for ConvWatch from https://github.com/megahertzok/convwatch\nThe complete matching source is convwatch-decoder-source.tar.xz on the same release page.\n' > $BUILD/pack/dsd-neo/share/doc/SOURCE
  tar -C $BUILD/pack --owner=0 --group=0 --sort=name -cJf "$out/convwatch-decoder-$arch.tar.xz" dsd-neo bin
  # The GPL asks for the source next to the program: theirs with our patch applied, plus our own.
  rm -rf $BUILD/src; mkdir -p $BUILD/src
  # Left out: its tests (which this build does not compile, and whose recordings have no clear license), and phone files.
  git -C $BUILD/dsd-neo ls-files -z -- ':!tests' ':!images' ':!android' | tar -C $BUILD/dsd-neo --null -T - -cf - | (mkdir $BUILD/src/dsd-neo && tar -C $BUILD/src/dsd-neo -xf -)
  for f in rtl-sdr dsd-neo/build/install-linux/{deps-src/mbelib-neo,_deps/dsd_pffft-src,_deps/dsd_tetra_crypto-src}; do cp -a $BUILD/$f $BUILD/src/; done
  find $BUILD/src -name .git -prune -exec rm -rf {} +; rm -rf $BUILD/src/rtl-sdr/build
  cp -a "$HERE/native" "$HERE/decoder" "$HERE/install.sh" $BUILD/src/
  tar -C $BUILD --owner=0 --group=0 --sort=name -cJf "$out/convwatch-decoder-source.tar.xz" --transform 's/^src/convwatch-decoder-source/' src
  bundle_ref > "$out/ref"
}

prebuilt_json() { # folder url: what decoder/prebuilt.json holds
  python3 - "$1" "$2" "$(bundle_ref)" <<'PY'
import glob, hashlib, json, os, sys
folder, url, ref = sys.argv[1:]
files = {}
for p in sorted(glob.glob(folder + "/convwatch-decoder-*.tar.xz")):
    arch = os.path.basename(p)[len("convwatch-decoder-"):-len(".tar.xz")]
    if arch != "source":
        files[arch] = {"name": os.path.basename(p), "sha256": hashlib.sha256(open(p, "rb").read()).hexdigest(), "bytes": os.path.getsize(p)}
print(json.dumps({"ref": ref, "url": url, "files": files}, indent=1))
PY
}

bundle_try() { # Install a fresh build the way a user's computer would.
  local out; out=$(readlink -f "$1")
  packages
  prebuilt_json "$out" "file://$out" > "$HERE/decoder/prebuilt.json"
  prebuilt || die "The compiled decoder does not install here."
  have_all || die "The compiled decoder does not match the source."
  if ldd $DSD/bin/dsd-neo $HOME_DIR/bin/cwtuner $HOME_DIR/bin/cwtones | grep "not found"; then die "Libraries are missing."; fi
}

backup() { # Before a new version first runs: settings, users and the call log. Recordings are never touched.
  # Going back never needed the encryption keys, so no copies of them are kept, also not those of earlier versions.
  rm -f $BACKUP/*/keys.json $BACKUP/*/keyring.json
  [ -s $DATA/settings.json ] || return 0
  local was to
  was=$(cat $CONF/commit 2>/dev/null || git -C $SRC rev-parse -q --verify ORIG_HEAD || true)
  [ -n "$was" ] && [ "$was" != "$(git -C $SRC rev-parse HEAD)" ] || return 0
  mark step backup
  say "Saving a backup"
  to=$BACKUP/$(date +%Y%m%d-%H%M%S)
  install -d -m 700 $BACKUP "$to"
  (cd $DATA && for f in *.json password; do [ -f "$f" ] && [ "$f" != keys.json ] && [ "$f" != keyring.json ] && cp -p "$f" "$to/"; done; true)
  python3 - "$DATA/calls.db" "$to/calls.db" <<'PY'
import os, sqlite3, sys
if os.path.exists(sys.argv[1]):
    a, b = sqlite3.connect(sys.argv[1], timeout=30), sqlite3.connect(sys.argv[2])
    a.backup(b)
PY
  echo "$was" > "$to/commit"
  ls -1d $BACKUP/*/ | head -n -3 | xargs -r rm -rf
  # Nothing that needs protection stays readable in these copies: keys sent over the air that older versions logged with their
  # packet, and, once someone protects the keys, what was said in encrypted calls.
  python3 - "$DATA/keyring.json" $BACKUP/*/calls.db <<'PY'
import json, os, sqlite3, sys
todo = ["UPDATE frames SET raw=substr(raw,1,24) WHERE kind='PDU' AND length(raw)>24"]
if os.path.exists(sys.argv[1]) and json.load(open(sys.argv[1])).get("mode") != "open":
    todo += ["DELETE FROM texts WHERE call_id IN (SELECT id FROM calls WHERE enc)", "DELETE FROM recaps", "DELETE FROM incident_items WHERE call_id IS NULL AND by='Claude'"]
for f in sys.argv[2:]:
    if not os.path.exists(f):
        continue
    db = sqlite3.connect(f)
    for sql in todo:
        try:
            db.execute(sql)
        except sqlite3.OperationalError:
            pass  # from before there were any
    db.commit()
    if db.total_changes:
        db.execute("VACUUM")
    db.close()
PY
  echo "Backup saved."
}

rollback() {
  local from was f
  from=$(ls -1d $BACKUP/*/ 2>/dev/null | tail -1) || true
  [ -n "$from" ] || die "There is no backup to go back to."
  was=$(cat "$from/commit")
  git -C $SRC cat-file -e "$was" 2>/dev/null || die "The earlier version is no longer in the local copy."
  mark plan back restart; mark step back
  say "Going back to version $(git -C $SRC log -1 --date=short --format='%cd (%h)' "$was")"
  systemctl stop convwatch
  git -C $SRC checkout -q -f -B "$(git -C $SRC rev-parse --abbrev-ref HEAD)" "$was"
  # Keys, names and calls added since then stay. Only the files the older version reads differently go back.
  for f in settings.json password sessions.json; do [ -f "$from/$f" ] && install -m 600 -o convwatch -g convwatch "$from/$f" $DATA/$f; done
  mkdir -p $DATA/replaced && chown convwatch:convwatch $DATA/replaced && chmod 700 $DATA/replaced
  [ -f "$from/users.json" ] || { [ -f $DATA/users.json ] && mv $DATA/users.json $DATA/replaced/; }
  # Otherwise tonight's update would bring the problem straight back.
  sed -i 's/"auto_update": true/"auto_update": false/' $DATA/settings.json
  git -C $SRC log -1 --date=short --format='%cd (%h)' > $CONF/version; echo "$was" > $CONF/commit
  rm -rf "$from"
  mark step restart
  systemctl start convwatch
  echo "Done. Nightly updates are off so this version stays. Your calls and recordings are all still here."
}

check() {
  mark plan github; mark more; mark step github
  local branch; branch=$(git -C $SRC rev-parse --abbrev-ref HEAD)
  git -C $SRC fetch -q origin "$branch"
  git -C $SRC rev-list --count HEAD..FETCH_HEAD > $ADMIN/behind
  git -C $SRC show FETCH_HEAD:CHANGELOG.md > $ADMIN/changelog.md 2>/dev/null || : > $ADMIN/changelog.md
  chmod 644 $ADMIN/behind $ADMIN/changelog.md
  if [ "$(cat $ADMIN/behind)" = 0 ]; then echo "You have the newest version."; else echo "An update is ready to install."; fi
}

service() {
  mark step service
  say "Setting up the service"
  getent group plugdev >/dev/null || groupadd -r plugdev
  getent group dialout >/dev/null || groupadd -r dialout
  id convwatch >/dev/null 2>&1 || useradd -r -d $DATA -s /usr/sbin/nologin convwatch
  usermod -aG plugdev,dialout convwatch
  install -d -m 700 -o convwatch -g convwatch $DATA
  chown -R convwatch:convwatch $DATA
  install -d -m 755 $ADMIN $CONF
  offer_rollback
  git -C $SRC log -1 --date=short --format='%cd (%h)' > $CONF/version
  git -C $SRC rev-parse HEAD > $CONF/commit
  chmod 644 $CONF/version $CONF/commit
  if [ ! -s $CONF/key.pem ] || [ ! -s $CONF/cert.pem ]; then
    openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 3650 -subj "/CN=$(hostname)" \
      -addext "subjectAltName=DNS:$(hostname),DNS:$(hostname).local" -keyout $CONF/key.pem -out $CONF/cert.pem 2>/dev/null
  fi
  chown root:convwatch $CONF/key.pem && chmod 640 $CONF/key.pem && chmod 644 $CONF/cert.pem
  cat > /etc/systemd/system/convwatch.service <<U
[Unit]
Description=ConvWatch radio monitor
After=network.target
StartLimitIntervalSec=0
[Service]
User=convwatch
ExecStart=/usr/bin/python3 -B $SRC/server.py
Restart=always
RestartSec=5
TimeoutStopSec=20
KillMode=mixed
NoNewPrivileges=yes
ProtectSystem=strict
ReadWritePaths=$DATA
ProtectHome=yes
PrivateTmp=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
[Install]
WantedBy=multi-user.target
U
  cat > /etc/systemd/system/convwatch-admin.path <<U
[Unit]
Description=ConvWatch system task requests
[Path]
PathExists=$DATA/admin.request
[Install]
WantedBy=multi-user.target
U
  cat > /etc/systemd/system/convwatch-admin.service <<U
[Unit]
Description=ConvWatch system task
[Service]
Type=oneshot
TimeoutStartSec=infinity
ExecStart=/bin/bash $SRC/install.sh requested
U
  cat > /etc/systemd/system/convwatch-nightly.service <<U
[Unit]
Description=ConvWatch nightly update
[Service]
Type=oneshot
TimeoutStartSec=infinity
ExecStart=/bin/bash $SRC/install.sh nightly
U
  cat > /etc/systemd/system/convwatch-nightly.timer <<U
[Unit]
Description=ConvWatch nightly update
[Timer]
OnCalendar=*-*-* 03:30
RandomizedDelaySec=45m
[Install]
WantedBy=timers.target
U
  cat > /etc/systemd/system/convwatch-booted.service <<U
[Unit]
Description=ConvWatch note a restart
[Service]
Type=oneshot
ExecStart=/bin/bash $SRC/install.sh booted
[Install]
WantedBy=multi-user.target
U
  cat > /etc/systemd/system/convwatch-tunnel.service <<U
[Unit]
Description=ConvWatch Cloudflare tunnel
After=network-online.target convwatch.service
Wants=network-online.target
StartLimitIntervalSec=0
[Service]
Type=notify
DynamicUser=yes
LoadCredential=token:$CONF/tunnel.token
ExecStart=/usr/bin/cloudflared --no-autoupdate tunnel run --token-file %d/token
TimeoutStartSec=60
Restart=always
RestartSec=10
[Install]
WantedBy=multi-user.target
U
  printf '#!/bin/sh\nexec /usr/bin/python3 -B %s/cli.py "$@"\n' $SRC > /usr/local/bin/convwatch
  chmod 755 /usr/local/bin/convwatch
  if command -v firewall-cmd >/dev/null && firewall-cmd -q --state 2>/dev/null; then
    firewall-cmd -q --permanent --add-port=8443/tcp && firewall-cmd -q --add-port=8443/tcp || true
  fi
  systemctl daemon-reload
  systemctl enable -q convwatch convwatch-admin.path convwatch-nightly.timer convwatch-booted
}

WHO="" PASS=""
ask_admin() { # Asked before the long part, so nobody has to sit and wait for the question.
  [ -s $DATA/users.json ] || [ -s $DATA/password ] && return 0
  [ -r /dev/tty ] && { : < /dev/tty; } 2>/dev/null || return 0
  local b
  echo; echo "Create the administrator. Everyone else is added in the web page."
  while :; do
    read -rp $'\nAdministrator username [admin]: ' WHO < /dev/tty; WHO=${WHO:-admin}
    [[ $WHO =~ ^[A-Za-z0-9][A-Za-z0-9._@-]{1,39}$ ]] || { echo "Use 2 to 40 letters, digits, dots, dashes, underscores or @."; continue; }
    break
  done
  while :; do
    read -rsp $'Password (8 or more characters): ' PASS < /dev/tty; echo
    [ ${#PASS} -ge 8 ] || { echo "That is too short."; continue; }
    read -rsp $'Type it again: ' b < /dev/tty; echo
    [ "$PASS" = "$b" ] && break
    echo "Those did not match."
  done
  echo; echo "That is all the questions. You can walk away now."
}

save_admin() {
  runuser -u convwatch -- python3 -B $SRC/server.py has-users && return 0
  if [ -n "$PASS" ] && printf '%s\n' "$PASS" | runuser -u convwatch -- python3 -B $SRC/server.py set-password "$WHO" >/dev/null; then return 0; fi
  echo "There is no administrator yet. Run: sudo convwatch password <username>"
}

copy_source() { # The running copy is its own clone, owned by root, so updates never depend on your folder.
  [ "$HERE" = $SRC ] && return 0
  git -C "$HERE" rev-parse -q --verify HEAD >/dev/null 2>&1 || die "Run this from a git clone of ConvWatch."
  local url; url=$(git -c safe.directory='*' -C "$HERE" remote get-url origin)
  rm -rf $SRC.new && mkdir -p $HOME_DIR
  git -c safe.directory='*' clone -q "$HERE" $SRC.new
  git -C $SRC.new remote set-url origin "$url"
  rm -rf $SRC && mv $SRC.new $SRC
}

update() {
  mark plan github; mark step github
  say "Checking GitHub"
  local branch old
  branch=$(git -C $SRC rev-parse --abbrev-ref HEAD) old=$(git -C $SRC rev-parse HEAD)
  git -C $SRC fetch -q origin "$branch"
  git -C $SRC merge -q --ff-only FETCH_HEAD
  if [ "$old" = "$(git -C $SRC rev-parse HEAD)" ]; then mark more; echo "Already up to date."; return 0; fi
  git -C $SRC log --oneline "$old..HEAD"
  bash $SRC/install.sh apply   # the new version's own steps
}

plan() { # Only the steps that have something to do, so the percentage means something.
  local steps=packages
  if ! have_all; then
    if [ -n "$(bundle_info)" ]; then steps+=" download"; else
      [ "$(cat $DSD/.rtl-ref 2>/dev/null)" = 2.0.3 ] || steps+=" driver"
      [ "$(cat $DSD/.ref 2>/dev/null)" = "$(decoder_ref)" ] || steps+=" decoder"
      [ "$(cat $HOME_DIR/bin/.ref 2>/dev/null)" = "$(native_ref)" ] || steps+=" native"
    fi
  fi
  mark more "$steps service restart"
}

programs() { have_all || prebuilt || compile; }

restart() {
  mark step restart
  [ -z "${CW_PROGRESS:-}" ] || sleep 3 # long enough for an open web page to hear that it is about to lose us
  systemctl restart convwatch convwatch-admin.path
}

apply() { plan; packages; programs; usb_rules; backup; service; restart; }

serial_setup() {
  mark plan serial; mark step serial
  command -v raspi-config >/dev/null || die "This step is only for a Raspberry Pi with an MMDVM hat."
  raspi-config nonint do_serial_cons 1
  raspi-config nonint do_serial_hw 0
  local cfg=/boot/firmware/config.txt; [ -f $cfg ] || cfg=/boot/config.txt
  grep -q '^dtoverlay=disable-bt' $cfg || printf '\n[all]\ndtoverlay=disable-bt\n' >> $cfg
  systemctl disable -q hciuart 2>/dev/null || true
  touch /run/convwatch-reboot
  echo "Serial port set up. This computer must restart to finish."
}

tunnel_on() {
  mark plan tunnel; mark step tunnel
  local t=""
  if [ -f $DATA/tunnel.token ]; then t=$(head -c 4096 $DATA/tunnel.token | tr -d '\r\n'); rm -f $DATA/tunnel.token; fi
  if [ -z "$t" ] && [ -s $CONF/tunnel.token ]; then t=$(cat $CONF/tunnel.token); fi # turned off earlier, now back on
  [[ $t =~ ^eyJ[A-Za-z0-9_=-]{40,}$ ]] || die "No valid tunnel token was given."
  if ! command -v cloudflared >/dev/null; then
    say "Installing cloudflared from Cloudflare"
    if command -v dnf >/dev/null; then
      curl -fsSL https://pkg.cloudflare.com/cloudflared.repo -o /etc/yum.repos.d/cloudflared.repo && dnf install -y -q cloudflared
    else
    curl -fsSL https://pkg.cloudflare.com/cloudflare-public-v2.gpg -o /usr/share/keyrings/cloudflare-public-v2.gpg
    echo "deb [signed-by=/usr/share/keyrings/cloudflare-public-v2.gpg] https://pkg.cloudflare.com/cloudflared any main" \
      > /etc/apt/sources.list.d/cloudflared.list
    apt-get update -q && apt-get install -y -q cloudflared
    fi
  fi
  (umask 077; printf '%s\n' "$t" > $CONF/tunnel.token)
  systemctl enable -q convwatch-tunnel
  systemctl restart convwatch-tunnel || { journalctl -u convwatch-tunnel -n 15 --no-pager -o cat || true; die "The tunnel did not connect. Check the token."; }
  echo "Tunnel connected."
}

tunnel_off() { mark plan tunnel; mark step tunnel; systemctl disable -q --now convwatch-tunnel; echo "Tunnel is off. Its token is kept for when you turn it on again."; }

tunnel_forget() { mark plan tunnel; mark step tunnel; systemctl disable -q --now convwatch-tunnel 2>/dev/null || true; rm -f $CONF/tunnel.token; echo "Tunnel is off and its token is removed."; }

task() { # Runs one task with its output kept for the web page.
  local action=$1; shift
  install -d -m 755 $ADMIN
  exec 9>/run/convwatch-task.lock; flock -n 9 || die "Another ConvWatch task is running."
  local began before ok=0 why=""; began=$(date +%s) before=$(release)
  keep_leftover
  : > $ADMIN/log.txt; chmod 644 $ADMIN/log.txt
  status running "$action" ""
  if { command -v python3 && [ -f "$HERE/progress.py" ]; } >/dev/null; then
    local version; version=$(sed -n 's/^## \([^ ]*\).*/version \1/p' "$HERE/CHANGELOG.md" 2>/dev/null | head -1)
    [ "$action" = install ] || version=""
    # A copy, because an update replaces the file while it runs.
    install -m 644 "$HERE/progress.py" $ADMIN/progress.py; rm -f $ADMIN/progress.json
    { local code=0; CW_PROGRESS=1 bash "$HERE/install.sh" "$@" 2>&1 || code=$?; echo "@@exit $code"; echo $code > $ADMIN/code; } 9>&- \
      | python3 $ADMIN/progress.py $ADMIN "$action" "$version" 9>&- || true
  else
    { local code=0; bash "$HERE/install.sh" "$@" 2>&1 || code=$?; echo $code > $ADMIN/code; } 9>&- | tee -a $ADMIN/log.txt
  fi
  if [ "$(cat $ADMIN/code)" != 0 ]; then ok=1; why=$(grep -a '^ERROR: ' $ADMIN/log.txt | tail -1 | cut -c8- || true); fi
  offer_rollback
  # Filed first: the page looks for the log as soon as the status says the task is over.
  STATE=$([ $ok = 0 ] && echo done || echo failed) keep_log "$began" "${before:-?}" "$why"
  status "$([ $ok = 0 ] && echo done || echo failed)" "$action" "$why"
  return $ok
}

case "${1:-install}" in
  install)
    case "$(uname -m)/$(getconf LONG_BIT)" in aarch64/64|x86_64/64) ;; *) die "ConvWatch needs a 64-bit system. On a Pi, use Raspberry Pi OS (64-bit)." ;; esac
    command -v systemctl >/dev/null || die "ConvWatch needs a system that uses systemd."
    command -v git >/dev/null || packages
    ask_admin
    copy_source
    HERE=$SRC task install apply
    save_admin
    systemctl start convwatch-admin.path
    say "ConvWatch is running"
    echo "Open https://$(hostname -I | awk '{print $1}'):8443 and accept the certificate warning once."
    echo "Check on it any time with: sudo convwatch status" ;;
  apply) apply ;;
  requested)
    want=$(head -c 32 $DATA/admin.request 2>/dev/null | tr -cd 'a-z-') || true
    trap 'rm -f $DATA/admin.request' EXIT
    case "$want" in
      update) task update do-update ;;
      check) task check do-check ;;
      rollback) task rollback do-rollback ;;
      tunnel-forget) task tunnel-forget do-tunnel-forget ;;
      rtl-driver) task rtl-driver do-rtl-driver ;;
      serial-setup) task serial-setup do-serial-setup ;;
      tunnel-on) task tunnel-on do-tunnel-on ;;
      tunnel-off) task tunnel-off do-tunnel-off ;;
      reboot) rm -f $DATA/admin.request; systemctl reboot ;;
      *) die "Unknown task." ;;
    esac ;;
  nightly) if grep -q '"auto_update": true' $DATA/settings.json 2>/dev/null; then task update do-update; fi ;;
  booted) keep_leftover; status done booted "" ;;
  check|update|rollback|rtl-driver|serial-setup|tunnel-on|tunnel-off|tunnel-forget) task "$1" "do-$1" ;;
  do-update) update ;;
  do-check) check ;;
  do-rollback) rollback ;;
  do-rtl-driver)
    if tv_holds && [ -f $DSD/.rtl-ref ]; then usb_rules; systemctl restart convwatch; exit 0; fi # nothing to rebuild
    mark plan packages driver restart; packages; systemctl stop convwatch || true
    rm -f $DSD/.rtl-ref; programs; usb_rules; mark step restart; systemctl start convwatch ;;
  do-serial-setup) serial_setup ;;
  do-tunnel-on) tunnel_on ;;
  do-tunnel-off) tunnel_off ;;
  do-tunnel-forget) tunnel_forget ;;
  # For .github/workflows/decoder.yml
  bundle-ref) bundle_ref ;;
  bundle) bundle "$2" ;;
  prebuilt-json) prebuilt_json "$2" "$3" ;;
  bundle-try) bundle_try "$2" ;;
  *) die "Unknown task: $1" ;;
esac
