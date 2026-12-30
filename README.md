# ConvWatch

ConvWatch monitors conventional P25, DMR, analog FM and AM (aircraft) channels with a USB radio receiver, records every
transmission, and shows who talked, when, and how in a web page. It runs on a Raspberry Pi or any small Linux computer.

- Several channels at once from one dongle when they are close together, or by scanning when they are not
- Playback page: a timeline of transmissions that plays whole conversations, one after another
- Users and roles, down to which channels, talkgroups and encryption keys each person may hear
- Live channel display: radio ID, talkgroup, call type, emergency, encryption and signal quality
- Recordings with playback and download, live listening, search, and CSV export
- Logs emergency button presses that carry no voice, plus status messages, pages and radio checks
- Signaling log for the curious: P25 affiliations, registrations, status, data packets and raw hex
- MDC-1200 IDs, statuses and emergencies, on analog channels, and Quick Call II tones on analog and P25
- Maps transmissions from radios that send GPS
- Optional transcripts made on your own computer, searchable, that light up word by word during playback
- Completely optional recaps by Claude. Does nothing until you set it up with your own API key, and has a spending limit
- Optional noise cleanup for recordings of AM and analog channels, done on your own computer
- Encryption watchdog, unknown radio flags and keywords
- Incidents: group calls with notes, and export them as one file
- Encrypted backup, and an audit log of who changed what
- Optional alerts to Discord, Slack, Teams, Telegram, email and others, with their own schedules, and a weekly summary
- Tone-out alerts, a silent channel alarm and a radio report card
- Optional MQTT for Home Assistant
- Decodes AES-256, DES and ADP (ARC4) calls when you load the key. Calls with an unknown key are logged and muted
- Optional, advanced: lock keys and the recordings of encrypted calls with a passphrase, or keep keys in memory only
- Radio and talkgroup names, typed in or imported from CSV
- Audio kept for a number of days or until the folder reaches a size, whichever comes first. Star what you want to keep forever
- Finds an RTL-SDR dongle or MMDVM board, and repairs their drivers from the web page
- Runs entirely on your own network. Remote access through Cloudflare is optional and off by default

![The Calls page with three channels, one of them in use](docs/calls.png)

> **This is a hobby project for personal, non-commercial use only.** It is not meant for public safety or life-safety use.
> Do not rely on it to catch an emergency. Use it at your own risk. See [About this project](#about-this-project).

> **Claude is completely optional.** Out of the box, ConvWatch sends nothing to Claude or Anthropic. Nothing happens until you
> turn it on, add your own API key and pick which channels or talkgroups it may see. Never send it patient information,
> names of members of the public or addresses. See [Claude recaps](#claude-recaps-optional).

## Screenshots

The department, names and calls here are made up, and the radio traffic is simulated.

**Playback:** a timeline of transmissions. Play or download a whole conversation.

![The Playback page with a timeline and a list of conversations](docs/playback.png)

**Transcripts:** a ball hops along while the recording plays.

![A call playing while its transcript lights up word by word](docs/transcript.png)

**Reports:** the week at a glance.

![The Reports page with a chart of busy hours](docs/reports.png)

**Signaling log:** what radios send besides voice, with the raw data.

![The signaling log with statuses, alarms and radio checks](docs/signaling.png)

**On a phone:**

<img src="docs/phone.png" width="280" alt="The Calls page on a phone"> <img src="docs/phone-playback.png" width="280" alt="The Playback page on a phone">

## Shopping list

What I would buy to build one. These are plain links, not affiliate links, and I make nothing from them. Listings change, so
check the details before you order.

| Part | What it is for | Link |
|---|---|---|
| Raspberry Pi 5 kit | The computer. Pick a version that includes the 27 W power supply, or buy one with it | [iRasptek Raspberry Pi 5 kit with active cooler](https://www.amazon.com/dp/B0D4TH2BS1) |
| USB radio receiver | Hears the radio traffic. One covers about 1.9 MHz at a time, so buy a second for channels farther apart | [RTL-SDR Blog dongle](https://www.amazon.com/dp/B0H2X7CGQQ) |
| Powered USB hub | Only for two or more dongles. They are too wide to sit side by side in a Pi's USB ports | [Sabrent HB-UMP3 powered USB hub](https://www.amazon.com/dp/B00TPMEOYM) |
| Antenna | Tri-band: VHF, UHF and 700/800 MHz. Check that it covers your frequency | [Tram pre-tuned tri-band NMO antenna](https://www.amazon.com/dp/B0FBT62GYG) |
| Antenna mount | Magnetic base for the antenna, with about 16 feet of cable ending in a PL-259 plug | [HYS TC-MB90 NMO magnetic mount](https://www.amazon.com/dp/B077HWTJTL) |
| Adapter | Joins the mount's PL-259 plug to the dongle | [CNARIO SMA to UHF adapter](https://www.amazon.com/dp/B0DXCYMT2S) |

You also need:

- **A microSD card,** 32 GB or larger, unless your kit includes one. Recordings are small. A better card lasts longer.
- **A steel surface under the magnetic mount,** such as a filing cabinet or a baking sheet. The antenna needs the metal to
  work properly, not only to hold on.

Good to know:

- The adapter has to be **SMA male** on one end and **SO-239 (UHF female)** on the other. The dongle's jack is SMA female and
  the mount's cable is PL-259 male.
- A short adapter *cable* is easier on the dongle than a solid adapter, because a heavy coax cable pulls on the USB port.
- RTL-SDR Blog V3, V4 and V4L dongles are all supported. ConvWatch builds its own driver, new enough for the V4L.
- A Raspberry Pi 4 works too. That is what mine runs on.
- With two or more dongles, use a hub that has its own power supply. An extension cable did not work for me: the Pi never
  saw the second dongle.
- Each dongle needs an antenna. Two dongles means a second antenna, mount and adapter, or a splitter made for receiving.
- Two dongles usually ship with the same serial number. See [Labeling two or more dongles](#labeling-two-or-more-dongles).

## Install

You do not need a Raspberry Pi. Any 64-bit Linux computer with systemd works, including a mini PC.

| System | Status |
|---|---|
| Raspberry Pi 4 or 5, 64-bit Raspberry Pi OS | Supported. In use on a Pi 4 |
| Ubuntu 24.04, Debian 12 or newer (Intel, AMD or ARM) | Supported. Installer tested on Ubuntu 24.04 |
| CentOS Stream 10, Rocky 10, Alma 10, Fedora | The decoder installs there in automatic tests. Nobody has run the whole thing on one yet |

On Raspberry Pi OS, Debian or Ubuntu:

```sh
sudo apt install -y git
git clone https://github.com/megahertzok/convwatch
sudo convwatch/install.sh
```

On CentOS Stream, Rocky, Alma or Fedora, use `sudo dnf install -y git` for the first line. The rest is the same.

It asks for the administrator's username and password first, then shows its progress. Everyone else is added in the web page. The decoder is
downloaded ready to run, which takes a minute or two. If that fails, your computer compiles it, which takes a Pi 4 half an hour or so.
Then open `https://<its address>:8443`. The browser warns about the certificate because ConvWatch made its own.
Accept it once, sign in, and add your channel under Settings, Channels.

ConvWatch starts by itself whenever the computer boots, including after a power loss.

A virtual machine works only if you pass the USB receiver through to it.

## Receivers

| | RTL-SDR dongle | MMDVM board or hat |
|---|---|---|
| Frequencies | Any the dongle tunes | Usually parts of 144, 222, 420 and 900 MHz only |
| Signal strength display | Yes | No |
| Simulcast (LSM) systems | Yes, set modulation to CQPSK | No |
| Setup | Plug it in | Plug it in. A GPIO hat also needs the serial port turned on in Settings |
| Channels at once | Several | One |
| Channel types | P25, DMR, analog FM, AM | P25 only |

An MMDVM board needs standard MMDVM firmware. ConvWatch only receives. It never sends the board anything to transmit.

## Pausing a channel

Select the pause button on a channel, on the Calls page or under Settings, Channels. Choose a time, or pause it until you
resume it. Nothing on it is heard or recorded meanwhile. Other channels on the same dongle drop out for a couple of seconds
while the receiver adjusts. If a dongle has to scan, pausing the far channel also stops the scanning.

## Labeling two or more dongles

New dongles usually all have the same serial number, `00000001`. Nothing can tell them apart, and they can swap places after
a restart. Give each one its own number and write it on the outside.

You need the dongles, a powered USB hub, and a label maker or a marker.

**The easy way:** open **Settings > Receivers** and select **Label my dongles**. It tells you when to plug in and unplug each
one, writes the number, and asks which dongle hears which channels. Monitoring pauses
while you do it and starts again by itself if you close the page.

**On the command line:**

1. Unplug every dongle, then plug in only the first one.
2. Run `sudo convwatch dongles serial CW01` and answer `y`.
3. Write CW01 on the dongle, then unplug it.
4. Repeat for the next one with `CW02`, and so on.
5. Plug them all in and run `sudo convwatch dongles`. Each should show its own serial number.
6. Under **Settings > Receivers**, enter the matching serial number for each receiver.

If a dongle is missing from the list, try another port, and check its switch if your hub has one. Running `lsusb` should show
one `0bda:2838` line per dongle. If it does not, the problem is the port, the cable or the power, not ConvWatch.

## Several channels, and scanning

Add as many as 12 channels under Settings, Channels. One RTL-SDR hears about 1.9 MHz of spectrum at a time:

- **Close together (all within about 1.9 MHz):** every channel is received at once. Nothing is missed, even when two talk
  at the same time.
- **Farther apart:** the dongle has to scan. It hops between groups of channels, stops on a call, waits a moment for the
  reply, and moves on.

Scanning has real costs, and ConvWatch asks you to accept them before it starts:

- While it follows a call in one group, calls in the other groups are missed completely.
- The first fraction of a second of a call can be cut. An encrypted call can lose up to half a second more.
- Short bursts such as an emergency alarm or a status message can slip by between visits.

**Recommended:** a second RTL-SDR for the far group. Add it under Settings, Receivers. If you scan anyway, mark the channel
that matters most as priority, so it is visited between all the others. Each channel runs its own decoder, so a small
computer has a limit. A Pi 4 should manage a handful, but nobody has measured where it ends.

## Channel types

- **P25:** decodes any NAC (F7E) unless you limit it to one. Talkgroups are picked up from the traffic. Sort or filter
  calls by talkgroup, and see on the Talkgroups page which keys each one uses.
- **DMR:** conventional (Tier II) and simplex. Each timeslot is logged and recorded on its own. Limit it to one color code
  or slot if you need to. AES-256, DES and RC4 calls play when
  their key is loaded. Basic privacy plays when you set its key number (1 to 255) on the channel.
  Private alerts (Motorola calls them Call Alerts), radio checks and emergency alarms show in the call list. Text messages
  and locations show when the radios send them in a form the decoder reads. Motorola does not publish its alert format, so
  this follows what other open source DMR projects agree on. Remote monitor, radio disable and radio enable were matched
  to real radio traffic.
- **Analog FM:** records each transmission with its PL (CTCSS) tone or DPL (DCS) code. Limit a channel to one if you need to. If the radios send MDC-1200, calls show the unit ID,
  and statuses and emergencies are logged. Quick Call II tone pairs are logged and can be named.
- **AM, aircraft:** air traffic control and other AM voice. Enter the frequency as charts show it: 120.02 is saved as 120.025, and 8.33 kHz channel names
  such as 118.010 become their real frequency. The squelch learns the background noise and opens 10 dB above it. A pilot and a controller who answer
  each other within a second share one recording. There are no radio IDs or tones on AM, and "Correct frequency drift automatically" is not used, because
  aircraft carriers are offset on purpose. Airport weather (ATIS, AWOS) never pauses, so it makes one endless recording.
  If constant interference keeps the squelch open, choose the fixed squelch level, which analog FM has too. This was checked with a short
  recording of real AM radio and with simulated aircraft, not yet with an antenna.
- **Morse code** in recordings of analog and AM channels, such as the station ID of a repeater, is read and shown as text with its own label. It has to
  be a tone that goes on and off, at 5 to 40 words a minute, with at least three characters. An ID under someone's voice is often still read, one buried
  in noise is not. A Morse ID that a digital channel sends in FM is only heard on the types that include analog. A radio that sends Morse by switching
  its carrier on and off (CW) is not read. This was checked with one real station ID and with simulated ones.
- **P25 and analog**, **DMR and analog:** for a frequency that carries both. Each call is logged and recorded as what it was. Two decoders
  share the signal, and the analog one gets silence while the other hears digital, so digital calls are not recorded a second time as noise.
  Analog sound runs about 0.6 seconds behind because of that. It uses more of the processor than a plain channel. "Correct frequency drift
  automatically" does not work on a receiver with such a channel, so set its correction by hand. A digital signal too weak to
  decode can still open the analog squelch. This was checked with replayed signals, not yet on the air.
- **P25 and DMR:** listens for both on the same frequency.

The MDC-1200 decoder has only been checked against test signals I generated, not yet against real radios.

## Encryption keys

| Type | Key length | Notes |
|---|---|---|
| AES-256 | 64 hex digits | P25 and DMR |
| DES-OFB, DES-XL | 16 hex digits | One entry covers both. DES-XL has not been tested against a real radio |
| ADP / ARC4 | 10 hex digits | P25 ADP and DMR Enhanced Privacy |

Under Settings, add the key ID (KID) your radios use and the key. Use the KID, not the CKR or slot number. There is a hex
box and a decimal box for the ID, and each fills in the other. Not sure of the KID? Key up once: Settings lists key IDs heard
on the air that you have no key for. The call log shows a key's name instead of its ID once you name it.

**Key containers:** Import keys also takes an `.ekc` file from KFDtool or kfdekc. It asks for the password of the container, shows which keys
it found, and imports the traffic keys (TEKs) after you confirm. The password is used once and not kept. KEKs are skipped, because they only
protect other keys on their way to a radio.

To load many keys at once without one, download the sample CSV from that page, fill it out and import it. ConvWatch shows what it will do
with each line before it saves anything. Key IDs can be hex or decimal, and keys can be upper or lower case. In Excel, format
the ID and key columns as Text first, or it will quietly damage them. Delete the file afterward, because it holds your keys.

### Key protection (optional, advanced)

**This is completely optional. You do not have to set anything up.** By default ConvWatch keeps keys in a file only the service can read,
and everything works by itself after a power cut. Skip this unless your agency needs keys and recordings to be unreadable on a stolen SD
card, and somebody is there to type a passphrase after every reboot.

To turn it on, choose one of the two protected ways under Settings, Encryption keys, Key protection:

| | Keys | Recordings and transcripts of encrypted calls | After a reboot or power cut |
|---|---|---|---|
| **As a file** (default) | Not encrypted, in `/var/lib/convwatch`, readable only by the service and root | Not encrypted | Works by itself |
| **Locked with a passphrase** (advanced) | Encrypted on the disk | Encrypted on the disk | Encrypted calls are muted and their recordings locked until an administrator types the passphrase |
| **In memory only** (advanced) | Never written, only the names and key IDs | Encrypted on the disk | Type the passphrase for the recordings, then enter or import the keys again |

The passphrase goes through scrypt and is never stored. Everything is encrypted with AES-256-GCM. Clear and analog calls stay as they are.
When you switch, ConvWatch encrypts the recordings you already have in the background, and the page shows how many are left. Going back to
As a file decrypts them again. **If you lose the passphrase, those recordings and keys are gone.**

Updates and restarts of ConvWatch itself do not lock or lose keys, only a reboot or power cut does. **Lock now** does it by hand. While
something waits for you, a notice stays on top of every page, and alert destinations with "Something needs you" ticked get a message, with
reminders every few hours until it is solved. Choose how often under Settings, Alerts.

P25 systems with a KMF (key management facility) replace their TEKs (traffic encryption keys) regularly. An encrypted call can be
decrypted at any later time by someone who recorded the radio signal and gets hold of its TEK. In memory only leaves no such copy
behind. ConvWatch does not receive keys over the air (OTAR), so enter or import each new TEK yourself.

**Keys sent over the air are never logged,** whichever way you choose. Key management travels in data packets, and the decoder may even
decrypt a packet if you loaded the key for it. Of such a packet, and of any packet with user data, only the header reaches the signaling
log: who, when and what kind. Its contents are dropped before anything is written. The first start of 1.18 also removes such contents from
the log that older versions left, and the next update removes them from the backups that updates make.

What this does not protect:

- **Who called whom and when.** The call log, radio IDs, names, positions and text messages from radios are not encrypted.
- **Someone who is root while the keys are unlocked** can read them from memory. The decoder needs them there.
- **What leaves this computer.** Alerts, recaps by Claude and MQTT still send what you turned on for them, a transcript helper still gets the
  audio, and anything you download or export is not encrypted.
- **What was stored before you switched.** ConvWatch overwrites and deletes it, and the next update removes such transcripts from the backups that
  updates make, but deleted data can sometimes be recovered from an
  SD card. For keys that matter, change them in the radios, or start with a new card.
- **Swap.** A computer that is low on memory may move some of it to its disk. The page warns if swap on a disk is turned on.
- **Going back to a version before 1.18.** It cannot read locked keys or recordings, and shows locked
  transcripts as a row of random letters. All of it works again after you update.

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
Status messages, call alerts, radio checks and inhibits are logged too. Everything else a radio sends goes to the signaling log under Settings, Logs: affiliations, registrations, data packets,
encryption sync, voice link control and anything unrecognized, all with raw hex. Nothing in that log counts as a call.

DMR signaling only shows on a channel whose type is DMR, or P25 and DMR. A P25 channel ignores it. Plain DMR catches short
bursts more reliably than the combined type.

A few labels there come from watching real radios instead of a published document. Those show how sure they are and why.
They are defined together at the top of `signaling.py`.

## Playback

The Playback page lays recordings out on a timeline, one row per talkgroup. Select a block, a conversation or **Play all**,
and it plays one transmission after another. Skip the silence or keep the pauses, change the speed, or let it keep going as
new calls come in. Download one transmission, a conversation, or everything shown as a single file.
From any single recording, **Play on from here** opens the same view at that call.

**Manage recordings** on the Calls page downloads or deletes many at once: all of them, or only a channel, talkgroup, radio or
time range. Starred recordings and recordings in an incident are never deleted this way. Only administrators can delete.

On the Radios page you can remove IDs you do not care about. They come back when heard again unless you say otherwise, and
**Show: Removed** puts them back.

To follow one talkgroup without leaving the Calls page, turn on **Keep playing the talkgroup** there. When a recording ends, the next
one on the same channel and talkgroup plays, until there are no more.

Star a recording or a conversation to keep it forever. Cleanup never deletes it, whatever the storage limits say.

## Incidents

An incident collects the calls that belong together. Add a call from the player, a whole conversation from the Playback page, or
everything on a channel or talkgroup between two times. Add notes, now or for an earlier time, and they line up with the calls.
**Export** makes a zip that opens on any computer: a page to read and play, the recordings, and a spreadsheet.

Recordings in an incident are kept until you delete it. Seeing incidents is its own permission. People still only see and hear
the calls their role includes, but notes are visible to everyone who can open the incident.

## Transcripts

Off until you turn them on under Settings, Transcripts, for a whole channel or for single talkgroups. The words
show in the call list, can be searched, and light up as the recording plays, with a ball hopping along. Select a word to
jump to it. Words the computer was unsure about have a dotted line.

They are made on your own computer by [whisper.cpp](https://github.com/ggml-org/whisper.cpp). Audio stays on your own computers. The
first time, it downloads the program and a speech model (32 to 190 MB). An interrupted download picks up where it stopped. Radio audio is hard to understand, so expect
mistakes, and never rely on a transcript for anything that matters. English only. Radio decoding always comes first, so on a
Pi the transcripts can lag behind when it is busy. The transcript of an encrypted call is stored in plain text, like its recording.

A transcript is only attempted when a voice is heard. A kerchunk, hiss or a squelch crash gets none, however long, and a quick
"copy" still does. Text the computer is very unsure of is dropped. Paging tones and beeps are silenced first. The recording
itself is never changed.

**Transcripts right now**, on the same settings page, shows the download, what is being written, what waits, how far behind it is
and when it should catch up. The Playback page has a short version. Newest calls go first.

**Earlier recordings**, on the same page, writes transcripts for what was recorded before you turned them on. Choose how many hours
or days to go back. While you choose, it shows how many recordings that is and
about how long the work will take. For that, ConvWatch times itself on one recording first.
New calls always go before these, and no alerts are sent for words in calls older than an hour. A long time back can keep a Pi
busy for days. **Clear the queue** stops it.

### Transcribe on another computer (optional)

Transcripts work a small Pi hard. A faster computer at home, such as a server or an old desktop, can write them instead. It is
free. It connects to the Pi, fetches each recording waiting for a transcript and sends back the words. You keep choosing what gets
transcribed on the Pi, and search, playback and alerts work as before.

1. On the Pi's web page: Settings, Transcripts, **Transcribe on another computer**, **Get a pairing code**.
2. On the other computer (64-bit Intel, AMD or ARM Linux with systemd, such as Debian, Ubuntu or Fedora):

   ```
   git clone https://github.com/megahertzok/convwatch
   sudo convwatch/helper-install.sh
   ```

3. Paste the pairing code when it asks.

It downloads the speech engine and the **small** model the first time. To use a lighter one, edit
`/etc/convwatch-helper/settings` and restart with `sudo systemctl restart convwatch-helper`. Watch it with
`journalctl -u convwatch-helper -f`. To update it, run `git pull` in that folder and then the installer again. Remove it with
`sudo convwatch/helper-install.sh uninstall`.

If it is switched off, the Pi writes the transcripts itself after about a minute and a half. Untick that box to have recordings
wait for it instead.

- **Both computers must be on the same network** (or a VPN between them). It does not work through the Cloudflare address.
- **The pairing code is a password.** It lets that computer fetch recordings waiting for a transcript. **Disconnect** or a new
  code shuts the old one out.
- **Audio goes to that computer** over an encrypted connection, and it checks that it is talking to your Pi. Use a computer you
  trust. It does not keep the recordings.
- If you replace the Pi's certificate or its address changes, make a new code and run `sudo convwatch/helper-install.sh pair`.

## Claude recaps (optional)

**This is completely optional. It does nothing until you set it up.** Skip this unless you want it. Nothing else depends on
it. It takes three deliberate steps before any text leaves your computer: turn it on, enter your own Anthropic API key, and
switch recaps on for a channel or talkgroup. After that, Claude by Anthropic writes short recaps of conversations, once each
ends, once a day, or when you press Recap. The report card comment button uses it too.

### Rules for using it

- **Personal, non-commercial use only.** Do not use it for a business, a paid service, dispatch, or an agency's official records.
- **No patient information.** No patient names, ages, dates of birth, medical details or anything else that identifies who is being treated.
- **No addresses, and no names, phone numbers or license plates of members of the public.**
- **ConvWatch cannot filter these out for you.** It sends the transcript as it is. If a channel or talkgroup can carry this kind of
  traffic, such as EMS, medical, fire or law enforcement, leave recaps switched off for it. If you are not sure, leave it off.
- **This is not a HIPAA-compliant system.** Do not put protected health information through it.
- **Anthropic's terms apply to you.** Using your own API key means you accept their
  [Commercial Terms](https://www.anthropic.com/legal/commercial-terms) and [Usage Policy](https://www.anthropic.com/legal/aup),
  even for a hobby. Read them. You are responsible for what you send and for being allowed to share it.

### What to know

- **Text leaves your computer.** Transcripts go to Anthropic. Audio and encryption keys never do, and the API does not take audio anyway.
- **You pick the traffic.** Every channel and talkgroup starts off. Nothing goes out from one you did not switch on, also not by hand. Calls that were encrypted on the air need one more switch.
- **You set the limit.** ConvWatch checks a monthly dollar limit before every request, and can spread it over the month. It counts only its own use.
- **Some Claude plans include API credits.** The settings page explains how to use them without paying extra. Leave auto-reload off in the Claude Console, because only that stops charges for certain.
- **Radio codes.** Codes differ between agencies, so list what yours mean. Claude uses that list first.
- **You set the tone.** Professional, blunt or sarcastic, plus your own instructions. Jokes are off when someone may be hurt.

Claude is told to leave such details out of what it writes. That is only a backstop: it happens after the text has already been
sent, and it can miss.

Recaps show on the Playback and Reports pages, and can go to the same places as alerts. They come from imperfect transcripts, so the
recording is what counts. **Length** decides how much is written: to fit the conversation, short, medium or detailed. The API key is stored on your computer, never shown again, and included in encrypted backups.

## Noise cleanup

Off until you tick a channel under Settings, Noise cleanup. Each new recording of that channel then gets a second copy with the hiss
turned down. It is meant for AM and weak analog channels. Digital voice has no hiss to take away, so P25 and DMR calls are left alone.

- **It runs on this computer.** The filter is [DeepFilterNet3](https://github.com/Rikorose/DeepFilterNet). It is downloaded once
  (about 10 MB) and then needs no internet. No audio leaves the computer. It works at the lowest priority, so radio decoding wins.
- **The original is always kept.** While a cleaned recording plays, the **Cleaned** button in the player switches to the original and back. Both are
  deleted together.
- **It takes away 18 dB at most.** At full strength it also erased weak voices in recordings from a real tower channel. Very weak voices
  can still get harder to make out, so compare with the original.
- **Listen live, transcripts, paging tones and Morse code use the original.** In tests on noisy AM, cleaning did not make transcripts
  reliably better.
- A PC needs about 0.1 seconds for each second of audio. A Raspberry Pi needs more, and that has not been measured yet. The settings page shows
  how fast your computer is and how much is waiting.

## Watch rules and alerts

Settings, Watch has one part per rule. Tick the channels it should count for, and save the whole page at once. Any talkgroup can
have an exception that wins over its channel:

- **Encryption watchdog:** calls must be encrypted, encrypted with one certain key, or clear. Leave it off where it does not matter.
- **Unknown radios:** flags radios that have no name yet. Name one and its flags go away.
- **Keep new radio IDs off the Radios list:** for a linked ham repeater, where IDs from all over the world pop in. The calls still
  show who talked, and a radio you name is always listed.

**Keywords** apply wherever transcripts are on. Calls are flagged when one is said. An alert carries the keyword and who said it, not
the rest of the transcript. The computer mishears words, so expect misses and false alarms.

Flags show in the call list and on the Reports page. To be told right away, add a destination under Settings, Alerts:

| Where | What you need |
|---|---|
| Discord, Slack, Google Chat | A webhook URL from the channel's settings |
| Microsoft Teams | A webhook URL from its Workflows app |
| Telegram | A bot, which takes a minute to make |
| Email with Microsoft 365 or Google Workspace | One app registration in your admin console, then a normal sign-in. No mail server, relay or app password. ConvWatch can send as that account but cannot read its mail |
| ntfy, Pushover | Their phone app |
| Webhook | Anything that accepts JSON, such as Home Assistant or Node-RED |

Each destination gets only what you pick: emergencies, the watchdog, unknown radios, keywords, radios being disabled or monitored
remotely, paging tones, a silent channel, a channel that stops working, recaps, or the weekly summary. Each can have its own days
and hours. Outside them messages are dropped, except emergencies.

**Tone-outs** work on analog channels and in P25 voice. Under Settings, Paging tones, add or name each Quick Call II pair to get "Station 2" instead of
the frequencies. Pairs that were heard are listed there too. Each destination gets
all tones, all named ones, or only the ones you pick, and a pair can also have destinations of its own. The alert goes out at once. If you
tick it, a second alert follows with the words of the next transmission, when that starts within 5 seconds of the tones or the voice goes on in the
same one. That call is turned into text even where transcripts are off.

P25 voice coding is made for speech and shifts tones by a few percent, while pager tones are only 3 percent apart. So a pair that was
only heard over P25 can be listed a step off. Correct it from your pager list when you name it. From then on pages over P25 match it. Two
pairs whose tones are next to each other can be mixed up over P25, and a pair whose own two tones are less than about 7 percent apart is not
recognized there. In a test with simulated P25 pages, 23 of 24 were found. It has not been checked with real radios.

**The silence alarm** is under Watch. Tick a channel and enter the hours. It is how you notice a repeater, antenna or receiver that quietly stopped. Messages are text only and pass through that company's servers. They never carry audio or
keys, and names and IDs can be left out. If the computer loses power or internet, no alert goes out. **Do not count on this for safety.**

## Home Assistant and MQTT (optional)

Off until you turn it on under Settings, Alerts. Turning it off again keeps your broker settings. ConvWatch publishes to your own broker, under the prefix `convwatch`:

| Topic | What it holds |
|---|---|
| `status` | `online` or `offline` |
| `channel/<number>` | JSON: state (`off`, `down`, `idle`, `talking`), radio, talkgroup, encrypted, emergency |
| `emergency` | `ON` or `OFF` |
| `event/<name>` | JSON for the same events alerts carry: emergency, tone, watchdog, quiet, keyword and so on |

Home Assistant finds the channels and the emergency sensor by itself. Text only, never audio or keys. These topics carry names,
the keyword for keyword events and what was said after tone-outs, so anyone who can read your broker can read them. Use a password and keep it on
your own network.

## Users and roles

Add people under Settings, Users and roles. A role sets what they may do, and which channels, talkgroups and encryption keys
they may hear. Three come built in: Administrator, Editor and Listener. Listeners do not see locations unless you allow it.

The server enforces the limits, not the web page. Someone limited to certain talkgroups or keys hears live audio about a
second late, because ConvWatch waits until it knows whose call it is.

## Map

Transmissions that carry a GPS position appear on the Map page and get a pin button in the call log. Each radio is shown where it
was last heard. Select one to see its trail, with arrows and a moving line for the direction, and press play to replay the trip.
A trail needs at least two positions more than about 10 m apart. If your device is set to reduce motion, the moving line starts switched off.
**What is shown** turns each part on or off for your browser. Lines join the positions radios sent, not the roads they took. The map background is
loaded by your browser from OpenStreetMap, so that service sees which area you are viewing. It is not sent radio IDs,
positions or audio.

## Backup and restore

SD cards die. Under **Settings > Updates and backup**, **Download backup** makes one encrypted file with your settings, encryption keys, names,
users, passkeys and alerts. Recordings and the call log are not in it. It asks for your password or passkey again first, because it is
the one way keys leave the computer. Keep the file somewhere else, and do not lose the passphrase. Nobody can open it without that.

To restore, install ConvWatch, sign in, and open the file under **Restore**. You choose which parts to bring back. What was there
before is kept in `/var/lib/convwatch/before-restore`. Remote access needs the Cloudflare command again. Passkeys keep working if the address is the same.

## System health

**Settings > System** shows how busy the processor, memory, disk and network are, the temperature, and which part of ConvWatch uses
what, with a history of up to 90 days. The storage limits are there too. A red bar on every page tells administrators when the disk or memory
runs low, the processor is overloaded, or the computer is too hot. On a Raspberry Pi it also warns about a weak power supply. To
get that as a message, tick it for a destination under Alerts.

## Audit log

**Settings > Audit log** shows who changed what, sign-ins, wrong passwords, and downloads, with the time and whether it came from your own
network or the public address. It never contains keys or passwords. Playing a recording is not logged. It cannot be cleared from the
page, but anyone with root on the computer can change anything, so it is a record, not proof.

## Command line

```
sudo convwatch status            is everything working, and what to do if not
sudo convwatch fix               repair the install, permissions, driver and web server
sudo convwatch password [user]   set a password
sudo convwatch users             list who can sign in
sudo convwatch logs              follow the service log
sudo convwatch update            update from GitHub now
sudo convwatch rollback          go back to the version before the last update
sudo convwatch dongles           list RTL-SDR dongles, and give twins their own serial number
sudo convwatch driver            reinstall the RTL-SDR driver
sudo convwatch tunnel            optional: set up remote access (tunnel off turns it off, its token is kept)
sudo convwatch passkey [user]    make a one-time link that adds a passkey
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
5. In ConvWatch, open **My account**, select **Add a passkey**, and open the link on the phone or computer you will use.

For someone else, open **Users and roles** and make them a passkey link, or an **access code**: six digits that work once.
They type it at the public address and can then save a passkey of their own.

Once a passkey works, you never need the local page again. The public address does everything the local one does, including
users, encryption keys, receivers and updates. What each person can do still depends on their role.

The one difference is signing in. The public address never accepts a password, only passkeys and access codes. Access codes
expire, work once, are refused for administrators, and are all thrown away if somebody guesses wrong too often. Passkeys
belong to the address, so a new address needs new passkeys.

Two things to know before you manage it from far away:

- **An administrator's unlocked phone is full control.** A passkey sign-in lasts 30 days on that device. If one is lost, sign in
  somewhere else and remove its passkey, which signs it out at once.
- **Cloudflare decrypts the traffic it carries.** It could technically see and hear whatever you open through the tunnel, and
  read an encryption key while you type it in. The page never shows a saved key again. A backup contains keys kept as a file, encrypted with the passphrase of the backup. Locked keys stay locked in it as well, and keys kept in memory only are left out. If that bothers you, add keys on your own network.

If you ever lock yourself out, run `sudo convwatch passkey` on the server, or sign in with your password on your own network.

## Updates

Use **Settings > Updates and backup**, or `sudo convwatch update`. **Check for updates** shows what is new first. The same release notes
are in [CHANGELOG.md](CHANGELOG.md). Every update saves a backup, and **Go back** on the same page, or `sudo convwatch rollback`, returns to
the version before. Going back keeps calls, recordings, names and keys, puts the settings back to how they were just before that
update, and turns nightly updates off. The **Install log** on that page keeps what the last updates and rollbacks did.
 Nightly updates are off until you turn them on. Settings, keys,
names, recordings and the call log live outside the code, so updates never touch them and they never reach GitHub.

## Parts

Decoding is done by [DSD-neo](https://github.com/arancormonk/dsd-neo) (GPL-3.0), built from a pinned version with the small patch in
`decoder/`. GitHub compiles it in the open: the steps are in `.github/workflows/`, and the results are on the
[releases page](https://github.com/megahertzok/convwatch/releases) together with the matching source. The installer only accepts files
whose checksums are in this repository. To compile it yourself anyway, run `sudo CONVWATCH_COMPILE=1 convwatch/install.sh`.
DSD-neo's own notes list parts with unclear or noncommercial licenses, so do not use this commercially without checking them.

Noise cleanup uses [DeepFilterNet](https://github.com/Rikorose/DeepFilterNet) (MIT or Apache 2.0). Transcripts use [whisper.cpp](https://github.com/ggml-org/whisper.cpp) and OpenAI's Whisper models (both MIT). RTL-SDR
support comes from [rtl-sdr](https://github.com/osmocom/rtl-sdr). Maps use [Leaflet](https://leafletjs.com) and
[OpenStreetMap](https://www.openstreetmap.org/copyright).
The optional new look uses the [Roboto](https://github.com/googlefonts/roboto-classic) font (SIL Open Font License, `web/fonts/LICENSE`).
Its colors and type follow Motorola Solutions' public brand guide. It uses none of their logos or artwork, and ConvWatch is not
made, approved or supported by Motorola Solutions. Everyone starts with the Classic look, shown in the
screenshots here. Each person can switch under Settings, My account, Look.


## About this project

**Hobby use, at your own risk.** I built this for fun, for my own repeater. It is not meant for commercial or public
safety use, and it comes with no warranty or support promise. I am not a cybersecurity engineer. I have tried to make
sensible choices and there is no malice here, but review it yourself before you trust it with anything that matters.

**Your audio stays yours.** Nothing here copies, uploads or shares your audio, keys, logs or locations with any public
service, archive or feed. There is no telemetry and no account. ConvWatch contacts the internet only to install and update
itself, to load map images in your browser, and for things you choose to turn on: alerts (text only), the one-time speech
model download, the noise filter's download, Claude recaps (transcripts only, off by default), and the Cloudflare tunnel. If you set up a computer of
your own to write transcripts, audio goes to it over your own network. We are not the
government. We like small government and personal privacy, and this is built that way.

**Not affiliated with anyone.** ConvWatch is not connected to, endorsed by or a copy of GenWatch, Genesis or Motorola
Solutions. Those names belong to their owners. This is not trying to replace their products or take business from anyone.
If you run a professional system, buy the professional tools.

**Follow the law.** You are responsible for being allowed to monitor, decode and record the traffic you point this at.
Being allowed to listen does not always mean being allowed to repeat what you heard. That applies to transcripts, alerts,
MQTT, exports and Claude recaps alike.
