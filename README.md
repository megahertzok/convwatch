# ConvWatch

GenWatch for conventional. ConvWatch monitors one conventional P25, DMR or analog channel from a Raspberry Pi, records every
transmission, and shows who talked, when, and how in a web page served by the Pi.

- Live channel display: radio ID, talkgroup, call type, emergency, encryption and signal quality
- Recordings with playback and download, live listening, search, and CSV export
- Decodes AES-256 calls when you load the key. Calls with an unknown key are logged and muted
- Radio and talkgroup names, typed in or imported from CSV
- Audio kept for a number of days or until the folder reaches a size, whichever comes first
- Finds an RTL-SDR dongle or MMDVM board, and repairs their drivers from the web page
- Optional public access through a Cloudflare tunnel, with passkey sign-in only

## Install

You need a Raspberry Pi 4 or 5 with 64-bit Raspberry Pi OS, internet access, and a receiver.

```sh
sudo apt install -y git
git clone https://github.com/megahertzok/convwatch
sudo convwatch/install.sh
```

It asks you to choose a password. The decoder is compiled on the Pi, which is the slow part of the install.
Then open `https://<the Pi's address>:8443`. The browser warns about the certificate because the Pi made its own.
Accept it once, sign in, and set the frequency under Settings.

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
  or slot if you need to. AES-256 is the only DMR encryption supported.
- **P25 and DMR:** listens for both on the same frequency.
- **Analog FM:** records each transmission with its CTCSS or DCS tone. Analog carries no radio ID.

Analog and digital cannot be monitored at the same time.

## AES-256 keys

Under Settings, enter the key ID (KID) your radios use and the 64 hex digit key. Use the KID, not the CKR or slot number.
Not sure of the KID? Key up once: the call log shows the KID it heard, even without the key.

Keys never appear in the web page again after you save them. They are stored **unencrypted** on the Pi in
`/var/lib/convwatch`, readable only by the service and root. Recordings are stored decrypted. Anyone who takes the SD card
has both.

ConvWatch cannot tell a wrong key from a right one. If decoded calls sound like noise, check the key.

## Names

Type names on the Radios and Talkgroups pages, or import a CSV with one `ID,name` pair per line:

```
4001,Engine 1
4002,Battalion Chief
```

## Command line

```
sudo convwatch status            is everything working, and what to do if not
sudo convwatch fix               repair the install, permissions, driver and web server
sudo convwatch password          set a new web password and sign everyone out
sudo convwatch logs              follow the service log
sudo convwatch update            update from GitHub now
sudo convwatch driver            reinstall the RTL-SDR driver
sudo convwatch tunnel            set up public access (tunnel off turns it off)
sudo convwatch passkey           make a one-time link that adds a passkey
sudo convwatch passkeys          list passkeys (passkeys remove N removes one)
```

## Public access with Cloudflare

You need a domain that uses Cloudflare. No router ports are opened.

1. In the Cloudflare dashboard, open **Networking > Tunnels** and create a tunnel.
2. Copy the install command it shows. Do not run it.
3. In ConvWatch, open **Settings > Public access**. Enter your public address, paste the command, and turn on the tunnel.
   Or run `sudo convwatch tunnel` on the Pi.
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

Decoding is done by [DSD-neo](https://github.com/arancormonk/dsd-neo) (GPL-3.0), built from a pinned version. RTL-SDR
support comes from [rtl-sdr](https://github.com/osmocom/rtl-sdr).

You are responsible for being allowed to monitor, decode and record the traffic you point this at.
