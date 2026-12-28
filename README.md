# ConvWatch

ConvWatch monitors one conventional P25, DMR or analog channel with a USB radio receiver, records every
transmission, and shows who talked, when, and how in a web page. It runs on a Raspberry Pi or any small Linux computer.

- Live channel display: radio ID, talkgroup, call type, emergency, encryption and signal quality
- Recordings with playback and download, live listening, search, and CSV export
- Logs emergency button presses that carry no voice, plus status messages, pages and radio checks
- Maps transmissions from radios that send GPS
- Decodes AES-256, DES and ADP (ARC4) calls when you load the key. Calls with an unknown key are logged and muted
- Radio and talkgroup names, typed in or imported from CSV
- Audio kept for a number of days or until the folder reaches a size, whichever comes first
- Finds an RTL-SDR dongle or MMDVM board, and repairs their drivers from the web page
- Runs entirely on your own network. Remote access through Cloudflare is optional and off by default

> **This is a hobby project.** It is not meant for commercial, public safety or life-safety use. Do not rely on it to
> catch an emergency. Use it at your own risk. See [About this project](#about-this-project).

## Install

You do not need a Raspberry Pi. Any 64-bit Linux computer with systemd works, including a mini PC.

| System | Status |
|---|---|
| Raspberry Pi 4 or 5, 64-bit Raspberry Pi OS | Supported. In use on a Pi 4 |
| Ubuntu 24.04, Debian 12 or newer (Intel, AMD or ARM) | Supported. Installer tested on Ubuntu 24.04 |
| CentOS Stream 10, Rocky 10, Alma 10, Fedora | The installer has a path for these, but nobody has tested it yet |

On Raspberry Pi OS, Debian or Ubuntu:

```sh
sudo apt install -y git
git clone https://github.com/megahertzok/convwatch
sudo convwatch/install.sh
```

On CentOS Stream, Rocky, Alma or Fedora, use `sudo dnf install -y git` for the first line. The rest is the same.

It asks you to choose a password. The decoder is compiled on your computer, which is the slow part of the install.
Then open `https://<its address>:8443`. The browser warns about the certificate because ConvWatch made its own.
Accept it once, sign in, and set the frequency under Settings.

A virtual machine works only if you pass the USB receiver through to it.

## Receivers

| | RTL-SDR dongle | MMDVM board or hat |
|---|---|---|
| Frequencies | Any the dongle tunes | Usually parts of 144, 222, 420 and 900 MHz only |
| Signal strength display | Yes | No |
| Simulcast (LSM) systems | Yes, set modulation to CQPSK | No |
| Setup | Plug it in | Plug it in. A GPIO hat also needs the serial port turned on in Settings |
| Channel types | P25, DMR, analog FM | P25 only |

An MMDVM board needs standard MMDVM firmware. ConvWatch only receives. It never sends the board anything to transmit.

## Channel types

- **P25:** decodes any NAC (F7E) unless you limit it to one. Talkgroups are picked up from the traffic. Sort or filter
  calls by talkgroup, and see on the Talkgroups page which keys each one uses.
- **DMR:** conventional (Tier II) and simplex. Each timeslot is logged and recorded on its own. Limit it to one color code
  or slot if you need to. AES-256, DES and RC4 calls play when
  their key is loaded. Basic privacy does not.
- **P25 and DMR:** listens for both on the same frequency.
- **Analog FM:** records each transmission with its CTCSS or DCS tone. Analog carries no radio ID.

Analog and digital cannot be monitored at the same time.

## Encryption keys

| Type | Key length | Notes |
|---|---|---|
| AES-256 | 64 hex digits | P25 and DMR |
| DES-OFB, DES-XL | 16 hex digits | One entry covers both. DES-XL has not been tested against a real radio |
| ADP / ARC4 | 10 hex digits | P25 ADP and DMR Enhanced Privacy |

Under Settings, add the key ID (KID) your radios use and the key. Use the KID, not the CKR or slot number. There is a hex
box and a decimal box for the ID, and each fills in the other. Not sure of the KID? Key up once: Settings lists key IDs heard
on the air that you have no key for. The call log shows a key's name instead of its ID once you name it.

Keys never appear in the web page again after you save them. They are stored **unencrypted** on the server in
`/var/lib/convwatch`, readable only by the service and root. Recordings are stored decrypted. Anyone who takes the disk
or SD card has both.

ConvWatch cannot tell a wrong key from a right one. If decoded calls sound like noise, check the key.

## Names

Select any radio ID, talkgroup or status number in the web page to name it on the spot. The Radios and Talkgroups pages
can also import a CSV with one `ID,name` pair per line:

```
4001,Engine 1
4002,Battalion Chief
```

## Signaling, emergencies and status (P25)

Pressing the emergency button often sends only a short data burst, with no voice. ConvWatch logs it as an emergency alarm
and shows a red banner until someone clears it. Radios repeat these bursts, so one row shows how many times it was heard.
Status messages, call alerts, radio checks and inhibits are logged too. Anything it does not recognize is logged with its
raw data.

## Map

Transmissions that carry a GPS position appear on the Map page and get a pin button in the call log. The map background is
loaded by your browser from OpenStreetMap, so that service sees which area you are viewing. It is not sent radio IDs,
positions or audio.

## Command line

```
sudo convwatch status            is everything working, and what to do if not
sudo convwatch fix               repair the install, permissions, driver and web server
sudo convwatch password          set a new web password and sign everyone out
sudo convwatch logs              follow the service log
sudo convwatch update            update from GitHub now
sudo convwatch driver            reinstall the RTL-SDR driver
sudo convwatch tunnel            optional: set up remote access (tunnel off turns it off)
sudo convwatch passkey           make a one-time link that adds a passkey
sudo convwatch passkeys          list passkeys (passkeys remove N removes one)
```

## Remote access with Cloudflare (optional)

**You do not need this.** ConvWatch works fully on your own network without Cloudflare, a domain or any account. Set this
up only if you want to reach it from somewhere else. It is off until you turn it on.

You need a domain that uses Cloudflare. No router ports are opened.

1. In the Cloudflare dashboard, open **Networking > Tunnels** and create a tunnel.
2. Copy the install command it shows. Do not run it.
3. In ConvWatch, open **Settings > Remote access**. Enter your public address, paste the command, and turn on the tunnel.
   Or run `sudo convwatch tunnel` on the server.
4. Back in Cloudflare, open the tunnel's **Routes** tab and add a **Published application** for that address with the
   Service URL `http://localhost:8090`.
5. In ConvWatch, select **Add a passkey** and open the link on the phone or computer you will use.

The public address accepts passkeys only. The password does not work there. Keys, passkeys, the password and system tasks can
only be changed from your own network. Passkeys belong to the address, so a new address needs new passkeys. Cloudflare
decrypts the traffic it carries, so it is technically able to see and hear whatever you open through the tunnel.

## Updates

Use **Settings > Updates**, or `sudo convwatch update`. Nightly updates are off until you turn them on. Settings, keys,
names, recordings and the call log live outside the code, so updates never touch them and they never reach GitHub.

## Parts

Decoding is done by [DSD-neo](https://github.com/arancormonk/dsd-neo) (GPL-3.0), built from a pinned version with the small patch in
`decoder/`. RTL-SDR
support comes from [rtl-sdr](https://github.com/osmocom/rtl-sdr). Maps use [Leaflet](https://leafletjs.com) and
[OpenStreetMap](https://www.openstreetmap.org/copyright).

## About this project

**Hobby use, at your own risk.** I built this for fun, for my own repeater. It is not meant for commercial or public
safety use, and it comes with no warranty or support promise. I am not a cybersecurity engineer. I have tried to make
sensible choices and there is no malice here, but review it yourself before you trust it with anything that matters.

**Your audio stays yours.** Nothing here copies, uploads or shares your audio, keys, logs or locations with any public
service, archive or feed. There is no telemetry and no account. ConvWatch contacts the internet only to install and update
itself, to load map images in your browser, and through the Cloudflare tunnel if you choose to turn one on. We are not the
government. We like small government and personal privacy, and this is built that way.

**Not affiliated with anyone.** ConvWatch is not connected to, endorsed by or a copy of GenWatch, Genesis or Motorola
Solutions. Those names belong to their owners. This is not trying to replace their products or take business from anyone.
If you run a professional system, buy the professional tools.

**Follow the law.** You are responsible for being allowed to monitor, decode and record the traffic you point this at.
