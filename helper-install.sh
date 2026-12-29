#!/usr/bin/env bash
# Sets up the ConvWatch transcript helper on a faster Linux computer. The Pi does not need this.
#   sudo ./helper-install.sh             install, or update after "git pull"
#   sudo ./helper-install.sh pair        enter a new pairing code
#   sudo ./helper-install.sh uninstall
set -euo pipefail
HERE=$(cd "$(dirname "$(readlink -f "$0")")" && pwd)
APP=/opt/convwatch-helper CONF=/etc/convwatch-helper UNIT=/etc/systemd/system/convwatch-helper.service
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
[ "$(id -u)" = 0 ] || die "Run this with sudo."
command -v systemctl >/dev/null || die "This installer needs a Linux with systemd. See the README for running helper.py by hand."

if [ "${1:-}" = uninstall ]; then
  systemctl disable -q --now convwatch-helper 2>/dev/null || true
  rm -rf $APP $CONF $UNIT /var/lib/private/convwatch-helper /var/lib/convwatch-helper
  systemctl daemon-reload
  echo "Removed. On the Pi, select Disconnect under Settings, Watch and transcripts."
  exit 0
fi

case "$(uname -m)" in x86_64|aarch64) ;; *) die "Only 64-bit Intel, AMD and ARM computers are supported.";; esac
if ! command -v python3 >/dev/null || ! command -v xz >/dev/null; then
  if command -v apt-get >/dev/null; then apt-get update -q && apt-get install -y -q python3 xz-utils ca-certificates
  elif command -v dnf >/dev/null; then dnf install -y -q python3 xz ca-certificates
  else die "Install python3 and xz, then run this again."; fi
fi
python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || die "Python 3.9 or newer is needed."

install -d -m 755 $APP $CONF  # the service runs as its own user and must read the program
install -m 644 "$HERE"/*.py "$HERE"/speech.json $APP/
if [ "${1:-}" = pair ] || [ ! -s $CONF/code ]; then
  echo "On the Pi's web page: Settings, Watch and transcripts, Transcribe on another computer, Get a pairing code."
  read -r -p "Paste the pairing code: " code
  case "$code" in cw1.*) ;; *) die "A pairing code starts with cw1.";; esac
  (umask 077; printf '%s\n' "$code" > $CONF/code)
fi
[ -f $CONF/settings ] || printf '# Speech model: tiny, base or small (best). Restart the service after a change.\nMODEL=small\n# Processor cores to use. Empty means all but one.\nTHREADS=\n' > $CONF/settings

cat > $UNIT <<UNITEOF
[Unit]
Description=ConvWatch transcript helper
After=network-online.target
Wants=network-online.target

[Service]
DynamicUser=yes
StateDirectory=convwatch-helper
# The code is readable by root only. systemd hands the service its own copy.
LoadCredential=code:$CONF/code
EnvironmentFile=$CONF/settings
ExecStart=/usr/bin/env python3 -B $APP/helper.py --code-file \${CREDENTIALS_DIRECTORY}/code
Nice=5
Restart=always
RestartSec=10
NoNewPrivileges=yes
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes

[Install]
WantedBy=multi-user.target
UNITEOF
systemctl daemon-reload
systemctl enable -q convwatch-helper
systemctl restart convwatch-helper
echo
echo "Running. It downloads the speech model the first time (32 to 190 MB)."
echo "Watch it with:    journalctl -u convwatch-helper -f"
echo "Change the model: $CONF/settings, then sudo systemctl restart convwatch-helper"
