# Release notes

Newest first. ConvWatch shows this list under Settings, Updates and backup.

## 1.18 (not released yet)

- Fixed: keys sent over the air (OTAR) could end up in the signaling log, because it kept data packets whole, and a packet that the decoder could decrypt was logged decrypted. Now only the header of such packets is kept. Contents that older versions logged are removed at the first start. If your system sent keys over the air while ConvWatch was listening, treat an older copy of the call log as sensitive.
- New, optional and advanced: choose how encryption keys are kept, under Settings, Encryption keys, Key protection. You do not have to change anything. As a file like before, locked with a passphrase, or in memory only so they never reach the SD card. Locked keys need the passphrase after a reboot or power cut, not after an update.
- With either of the two protected ways, recordings, transcripts and recaps of encrypted calls are encrypted as well, including the ones you already have. They play as usual while the keys are unlocked, and need the passphrase after a reboot. New recordings go through memory, so they never reach the SD card in the clear.
- New: a notice on top of every page when something needs you, such as locked keys, with how many encrypted calls were missed since. The same goes out as an alert, with reminders until it is solved. Destinations that had "This computer runs low or hot" ticked get it too. Change that, and how often it reminds, under Settings, Alerts.
- New: Import keys opens encrypted key containers (.ekc) from KFDtool and kfdekc, with their password.
- Changed: the decoder's copy of the key list is now always in memory. The copies of keys in the backups that updates make are gone. Going back to an earlier version never used them.

## 1.17 (2026-12-30)

- New: noise cleanup for recordings of AM and analog channels, off until you tick a channel under Settings, Noise cleanup. An AI filter (DeepFilterNet3) turns down the hiss on this computer, and no audio leaves it. The original recording is always kept, and a button in the player switches between the two. Listen live is not cleaned. The speed on a Raspberry Pi has not been measured yet; the page shows it.
- New: transcripts for recordings you already had. Under Settings, Transcripts, Earlier recordings, choose how many hours or days to go back, and see about how long that takes before you start. New calls still go first.
- Fixed: writing the transcript of an old recording could send a watchdog or unknown radio alert, or hold back a keyword alert for a new call. Calls older than an hour are now marked without an alert.
- Changed: the Watch and Transcripts pages are grouped by what they do, with a checkbox per channel, instead of one block per channel. Each page has one Save button that stays in reach, says when something is not saved yet, and can undo your changes. Rules you already made are kept.
- Changed: talkgroups that differ from their channel are now one list per page, called Talkgroup exceptions.

## 1.16.1 (2026-12-30)

- Fixed: with a "P25 and analog" or "DMR and analog" channel, adding another channel after it could stop the receiver with "Address already in use". This came with 1.15. Settings and recordings are not affected.
- Fixed: the Channels page showed its Help link twice.

## 1.16 (2026-12-30)

- New: channel type "AM, aircraft" for air traffic control and other AM voice. Short names such as 120.02 and 8.33 kHz channel names such as 118.010 become the real frequency. Checked with a short recording of real AM radio and simulated aircraft, not yet with an antenna.
- New: a fixed squelch level for AM and analog FM channels, for places where constant interference keeps the automatic squelch open.
- New: an analog or AM call that has been on for more than 10 minutes says on the Live page that it is a continuous broadcast or interference.
- New: Morse code in recordings of analog and AM channels, such as the station ID of a repeater, is read and shown as text. It has its own label on Calls, in Playback, in incidents and next to the player. You can search for it, pick "Morse code" under Type, and find it in downloads. Recordings you already have are searched too, newest first.
- Fixed: a recording that held only Morse code could get a transcript made of names from "Words to expect" and of radios. The beeps are now kept away from the speech model, and such transcripts are removed.
- Changed: the squelch choice "Signal level" is now called "Automatic". It works as before.

## 1.15 (2026-12-30)

- New: channel types "P25 and analog" and "DMR and analog", for a frequency that carries both. Each call is logged as what it was. Checked with replayed signals, not yet on the air.
- New: Quick Call II tones are also heard in P25 voice, and listed under Paging tones to be named. P25 shifts tones a little, so a new pair can be a step off. Correct its frequencies when you name it, and later pages match it.
- New: choose which paging tones each alert destination gets: all, all named ones, or only the ones you pick.
- New: a second alert with the words of the next transmission, when it starts within 5 seconds of the tones. It works even where transcripts are off. Destinations you already have keep their setting, so tick it there if you want it.
- Changed: when several stations are paged in a row, the words that follow go to all of them.

## 1.14 (2026-12-29)

- New: Settings, Paging tones lists Quick Call II pairs. Name each one, add pairs before they are heard, and choose which destinations get a message for each.
- New: Help, with a setup list and answers that link to the page they are about. Each settings page links to its own answer.
- New: go back to the version before the last update from Settings, Updates and backup.
- New: the install log stays after an update or restart. The last 12 updates, rollbacks and other system tasks are kept.
- New: choose how long recaps are. The new default fits the conversation, so a long talk with several subjects gets a longer recap. Before, eight sentences was the most.
- New: custom colors under Appearance, in both looks.
- Changed: updates, release notes and install logs are on one card. Older release notes are folded away, and so are backup and restore.
- Changed: Watch and Transcripts are separate pages. Claude recaps and Remote access moved to the bottom of the settings list, under Optional extras.
- Changed: settings of a feature that is off are hidden. Turning MQTT, Claude recaps or remote access off takes effect at once and keeps everything you set. That includes the tunnel token, which you can remove with its own button.
- Fixed: a very long message to Pushover or ntfy is shortened. Before, it could be refused.

## 1.13 (2026-12-29)

- Fixed: a call or data message kept only the last position a radio sent, so its trail lost the ones before. Every position is now kept. Positions already lost cannot be brought back.
- Fixed: on the map, the moving line and arrows disappeared when positions were more than 15 minutes apart. They now cover the whole trail, and the part after a long silence is dotted.
- Fixed: the moving line never showed on devices set to reduce motion, even when it was switched on. It now starts switched off there, and you can turn it on under What is shown.
- Changed: positions 10 m apart now count as movement, down from 25 m. When a radio has no trail, the map says why.
- Changed: the channels no longer show on the Map page, so the map is larger. Emergency alarms still do.

## 1.12 (2026-12-28)

- New: an optional new look, with the pages in a rail on the left, larger type, and a channel panel that turns solid blue while someone is talking. Nothing changes until you pick it, and each person picks for themselves under Settings, My account, Look.
- New: remove radio IDs from the Radios page, one or many at a time. Each can come back when heard again or stay off for good, and can be put back.
- New: keep new radio IDs off the Radios list, per channel or talkgroup, for places like linked ham repeaters. Calls still show who talked. Under Settings, Watch and transcripts.
- New: Manage recordings on the Calls page. Download or delete all recordings, or only those of a channel, talkgroup, radio or time. Starred recordings and incidents are never deleted this way.
- New: Motorola DVRS registration requests and grants are named in the signaling log. The grant is marked low confidence, because other decoders read the same message as a radio finishing.
- New: the signaling log says how much DMR signaling each DMR channel has heard, or that no channel is set to DMR.
- Changed: every page now reaches the bottom of the browser window.
- Fixed: a radio alert sent several times in a row could be logged as sent once.

## 1.11 (2026-12-28)

- New: transcripts can be written by a faster computer at home. Run `helper-install.sh` on it and pair it under Settings, Watch and transcripts. Free, and nothing goes to the internet.
- Fixed: a transmission with paging tones followed by speech could get no transcript, or a garbled one.
- Fixed: with no names set up, some recordings with speech got no transcript.

## 1.10 (2026-12-28)

- New: tone-outs. Get an alert when paging tones drop on an analog channel, with what was said right after them if you want it.
- New: silence alarm. Set, per channel, after how many hours without a transmission to be told.
- New: a schedule for each alert destination: days and hours. Emergencies always come through.
- New: MQTT, off by default. Channel status, who is talking, emergencies and alert events for Home Assistant and the like.
- New: a radio report card on the Reports page, and a button to have Claude comment on it.
- Changed: transcripts are only made when a voice is heard. Kerchunks, hiss and squelch noise are skipped, short answers like "copy" are kept, and text the computer is very unsure of is thrown away.
- Changed: paging and alert tones are silenced before transcribing.
- Changed: the call list runs to the bottom of the screen.
- Changed: clearer rules for the optional Claude recaps (personal use only, no patient information or addresses), and Claude is told to leave such details out of what it writes.

## 1.9.1 (2026-12-28)

- Fixed: buttons and calls that sometimes needed a second click or tap. New traffic redrew the page in the middle of the press.
- Fixed: the talkgroup list closing by itself while open.
- New: tell Claude what your radio codes mean, for recaps, under Settings, Claude.

## 1.9 (2026-12-28)

- New: incidents. Group calls, add notes, and export it all as one zip with a readable page, the recordings and a spreadsheet. Recordings in an incident are not cleaned up.
- New: encrypted backup and restore, under Settings, Updates and backup. Settings, keys, names, users, passkeys and alerts in one file.
- New: an audit log of who changed, downloaded or signed in to what.
- New: keywords. Calls whose transcript has a word you choose are flagged, and can send an alert.
- New: Keep playing the talkgroup, a switch on the Calls page. After a recording ends, the next one on that talkgroup plays.
- New: trails on the map. Select a radio to see where it was, connected in order, with moving lines and arrows for the direction and a replay. What is shown can be switched on or off.
- New: see where the transcripts stand under Settings, Watch and transcripts, and on the Playback page: the download, the queue, how far behind it is and when it should catch up.
- New: Settings, System shows the processor, memory, storage, network and temperature, with up to 90 days of history. It warns when something runs low or the power supply is too weak, and alerts can carry that too. The storage limits moved there. Updates and backups have their own page.
- New: optional recaps by Claude with your own API key. Off by default, switched on per channel and talkgroup, with a monthly spending limit. Sends transcripts, never audio.
- Changed: the map shows only the last known position of each radio until you select one.
- Changed: the speech model downloads over several connections, drops slow ones, has a second source, and continues after an interruption instead of starting over.
- Changed: the public address can do everything the local page can: users, roles, encryption keys, alerts, receivers, updates and remote access itself. Only signing in with a password stays local.
- Changed: turning off remote access or changing its address warns you first when you are using it at that moment.

## 1.8 (2026-12-28)

- New: updates and installs download the decoder, compiled by GitHub, instead of compiling it for half an hour. Your computer still compiles it if the download fails or does not match its checksum.
- New: encryption watchdog. Set per channel and talkgroup whether calls must be encrypted, encrypted with one key, or clear, and calls that break the rule are flagged.
- New: flag radios that have no name yet, per channel and talkgroup.
- New: transcripts, per channel and talkgroup, off until you turn them on. They are made on this computer, can be searched, and light up word by word during playback.
- New: alerts to Discord, Slack, Microsoft Teams, Google Chat, Telegram, ntfy, Pushover or a webhook, and by email through Microsoft 365 or Google Workspace with a normal sign-in. Off until you add one.
- New: a Reports page, and a weekly summary that alerts can carry.
- New: star a recording or a conversation to keep it forever.
- New: DMR remote monitor, radio disable and radio enable are recognized, in older log entries too.
- Fixed: installing on small CentOS systems.

## 1.7 (2026-12-28)

- New: pause a channel for a while, or until you resume it, from the Calls page or from Settings, Channels.
- New: DMR private alerts, radio checks and emergency alarms show in the call list. Every other DMR control block is in the signaling log.
- New: download one transmission, a whole conversation, or everything on the Playback page as a single audio file.
- New: screenshots in the README.
- Fixed: downloaded recordings get a readable name with the radio, talkgroup and time.

## 1.6 (2026-12-28)

- Changed: tone squelch on analog channels is now a choice of PL (CTCSS) or DPL (DCS) with a list of tones and codes. No more typing D754N.
- Changed: the call list shows tones as PL 100.0 or DPL 754.

## 1.5 (2026-12-28)

- New: a guide that labels your dongles. Under Settings, Receivers, it walks you through plugging them in one at a time and gives each its own serial number.

## 1.4 (2026-12-28)

- New: import encryption keys from a CSV file, with a sample file to fill out. Upper and lower case both work.
- New: installs and updates show the steps, a percentage and the time left, in the terminal and in the web page.
- New: "sudo convwatch dongles" lists RTL-SDR dongles and can give one its own serial number.
- New: shopping list in the README.
- Changed: a fresh install asks its questions first, so you can walk away while it compiles.
- Fixed: with two identical dongles, the second one was shown as already in use and could not be added.

## 1.3 (2026-12-28)

- New: monitor several channels. Up to about 1.9 MHz apart, one dongle hears them all at once. Farther apart, it scans, after showing you what scanning can miss.
- New: use more than one RTL-SDR, and choose which channel goes on which dongle.
- New: Playback page with a timeline. Play a whole conversation, one transmission after another.
- New: users and roles. Limit people to certain channels, talkgroups or encryption keys. Your old password now belongs to the user "admin".
- New: one-time 6-digit access codes for signing in through the public address.
- New: signaling log with everything P25 radios send: affiliations, registrations, statuses, data packets, encryption sync, raw hex.
- New: Motorola talk permit requests are recognized and tied to the call that follows.
- New: MDC-1200 IDs, statuses and emergencies, and Quick Call II pages, on analog channels.
- New: DMR basic privacy, set by key number on the channel.
- New: release notes and a button to check for updates.
- New: every update saves a backup first. "sudo convwatch rollback" returns to the version before.
- Changed: settings are sorted into categories.
- Changed: the call list leaves out calls that could not be decoded. Choose "Not decoded" under Type to see them.
- Changed: unrecognized signaling moved from the call list to the signaling log.

## 1.2 (2026-12-28)

- New: emergency alarms without voice, status messages, pages and radio checks.
- New: map of radio locations.
- New: click any radio or talkgroup ID to name it. Key names show in the call log.
- New: key table with hex and decimal key IDs, DES and ADP keys.
- New: department name, logo, colors and light or dark theme.
- New: install steps for Ubuntu, Fedora and the CentOS family.

## 1.1 (2026-12-28)

- New: DMR and analog channels, "any NAC", and sorting by talkgroup.
- Fixed: the "Linux loaded its TV driver" loop. The dongle is taken back without a restart.
- Fixed: a restart no longer signs everyone out.

## 1.0 (2026-12-28)

- First version: one P25 channel, AES-256 decoding, recordings, call log, live listening, Cloudflare tunnel with passkeys.
