'use strict';
// ---- help: what is set up already, and one short answer per question with a link to the page that does it
// need: a permission, "admin", or nothing. cat: the settings page whose title gets a link to this answer.
const link = (hash, text) => ({hash, text});
const HELP = [
  {group: 'Everyday use'},
  {id: 'listen', q: 'How do I listen, and play what I missed?', text: ['Select Listen live at the top to hear calls as they happen.', 'Calls lists what was heard. Select the play button on a line, or open Playback to hear a whole period in a row. A star keeps a recording forever.'], links: [link('calls', 'Calls'), link('playback', 'Playback')]},
  {id: 'names', q: 'How do I give a radio or talkgroup a name?', need: 'names', text: ['Select its number anywhere in ConvWatch and type a name. It then shows by name everywhere, also in alerts and transcripts.', 'For many at once, import a CSV file on the Radios page. Each line is an ID, a comma, then the name.'], links: [link('radios', 'Radios'), link('talkgroups', 'Talkgroups')]},
  {id: 'map', q: 'Why is the map empty?', need: 'locations', text: ['Only radios that send their GPS position show on the map. The radio must have a GPS and be programmed to send it.', 'Under What is shown you can choose how long trails are and whether they move.'], links: [link('map', 'Map')]},
  {id: 'incidents', q: 'What are incidents for?', need: 'incidents', text: ['An incident collects the calls about one event, with your notes between them. You can download it with its recordings.'], links: [link('incidents', 'Incidents')]},
  {id: 'account', cat: 'account', q: 'How do I change my password or how ConvWatch looks for me?', text: ['Both are under My account. The interface you pick there, Classic or New, changes only what you see.', 'A passkey lets you sign in from outside with your phone or computer instead of a password.'], links: [link('settings/account', 'My account')]},
  {group: 'Receiving'},
  {id: 'receivers', cat: 'receivers', q: 'How do I set up a receiver?', need: 'admin', steps: ['Plug in the RTL-SDR dongle and its antenna.', 'Open Receivers and select Scan for hardware. The dongle should be listed.', 'If it is found but does not work, follow what the scan says. It can repair the driver for you.'], after: 'With more than one dongle, use the labeling guide on the same page, so they cannot swap places.', links: [link('settings/receivers', 'Receivers')]},
  {id: 'channels', cat: 'channels', q: 'How do I add a channel?', need: 'admin', steps: ['Open Channels and select Add channel.', 'Enter the frequency the repeater sends on, called its output.', 'Pick P25, DMR or Analog FM. The rest can stay as it is.'], after: 'If nothing is heard, check the frequency first, then the antenna. A NAC, color code or PL tone that does not match also keeps a channel silent, so clear those to test.', links: [link('settings/channels', 'Channels')]},
  {id: 'keys', cat: 'keys', q: 'How do I hear encrypted calls?', need: 'admin', text: ['Add the key under Encryption keys, with the same key ID the radios use. ConvWatch lists key IDs it has heard without having the key.', 'Only use keys you are allowed to have. Without the key a call is logged and stays silent.'], links: [link('settings/keys', 'Encryption keys')]},
  {id: 'tones', cat: 'tones', q: 'How do I set up Quick Call II paging tones?', need: 'admin', steps: ['Add the paging frequency under Channels, with the type Analog FM. Tones are only heard on analog channels.', 'Open Paging tones and add each pair with its name and its two frequencies. Your pager list or codeplug has them.', 'Under Alerts, add where messages go and tick Paging tones. In a pair you can also pick its own destinations.'], after: 'Do not know the frequencies? Wait for a page. Every pair that is heard shows up on the same page, ready to be named.', links: [link('settings/tones', 'Paging tones'), link('settings/channels', 'Channels'), link('settings/alerts', 'Alerts')]},
  {group: 'Knowing what happens'},
  {id: 'alerts', cat: 'alerts', q: 'How do I get a message when something happens?', need: 'admin', steps: ['Open Alerts and select Add a destination, such as Discord, email, ntfy or Pushover.', 'Follow the steps shown for it, and tick what you want to hear about.', 'Select Test to see that it arrives.'], after: 'Messages are text only. This computer needs power and internet to send one, so do not rely on it for safety.', links: [link('settings/alerts', 'Alerts')]},
  {id: 'watch', cat: 'watch', q: 'How do I catch radios talking in the clear, or unknown radios?', need: 'admin', text: ['Under Watch, each channel has its own rules, and a talkgroup can differ from its channel. You can flag calls with the wrong encryption, radios without a name, and channels that went quiet.', 'Keywords flag a call when one of your words was said. They need transcripts.'], links: [link('settings/watch', 'Watch')]},
  {id: 'transcripts', cat: 'transcripts', q: 'How do I turn speech into text?', need: 'admin', text: ['Turn on transcripts for a channel. The first time, ConvWatch downloads the speech model, then it writes the text on this computer.', 'If it falls behind, choose a faster model or let another computer on your network do the writing.'], links: [link('settings/transcripts', 'Transcripts')]},
  {id: 'reports', q: 'Where do I see how busy it was?', text: ['Reports shows any week or month: busy hours, talkgroups, radios and emergencies. It can be printed, and a weekly summary can be sent as an alert.'], links: [link('reports', 'Reports')]},
  {group: 'Running it'},
  {id: 'people', cat: 'people', q: 'How do I give someone else access?', need: 'admin', text: ['Add a user and pick a role. A role decides which channels, talkgroups and pages its people get.'], links: [link('settings/people', 'Users and roles')]},
  {id: 'look', cat: 'look', q: 'How do I change the colors, name or logo?', need: 'admin', text: ['Appearance sets the name, logo and colors for everyone. Pick Custom to use your own colors.'], links: [link('settings/look', 'Appearance')]},
  {id: 'updates', cat: 'updates', q: 'How do I update, or go back when an update is bad?', need: 'admin', text: ['Updates and backup has it all in one place: the update button, what is new, and the log of what the installer did.', 'Go back returns to the version before the last update. Your calls and recordings stay. Settings go back to how they were just before that update.', 'Download a backup now and then and keep it somewhere else. It is the way to move to a new SD card.'], links: [link('settings/updates', 'Updates and backup')]},
  {id: 'system', cat: 'system', q: 'It is slow, or the disk is full. What now?', need: 'admin', text: ['System shows how busy this computer is, how warm it gets and how much room is left. You can shorten how long recordings are kept there.'], links: [link('settings/system', 'System')]},
  {id: 'logs', cat: 'logs', q: 'Where do I see raw signaling?', need: 'expert', text: ['Logs lists what the radios send besides voice, with the raw bits. It is for finding out why something does not show as you expect.'], links: [link('settings/logs', 'Logs')]},
  {group: 'Optional extras'},
  {id: 'claude', cat: 'claude', q: 'Can Claude write recaps of conversations?', need: 'admin', text: ['Yes, if you want. You need your own API key from Anthropic, and transcripts of the channels you pick are sent there. Nothing is sent until you turn it on.', 'If recaps come out too short, change Length on the same page. Fits the conversation gives a long talk a long recap.'], links: [link('settings/claude', 'Claude recaps'), link('settings/transcripts', 'Choose channels')]},
  {id: 'remote', cat: 'remote', q: 'Can I reach ConvWatch away from home?', need: 'admin', text: ['Yes, through a Cloudflare tunnel with your own domain. Nothing on your router needs to be opened. Signing in from outside takes a passkey or a one-time code.'], links: [link('settings/remote', 'Remote access')]},
  {id: 'mqtt', q: 'Does it work with Home Assistant?', need: 'admin', text: ['Yes, over MQTT. Enter your broker at the bottom of the Alerts page and Home Assistant finds the channels by itself.'], links: [link('settings/alerts', 'Alerts')]},
];
const mayRead = t => !t.need || (t.need === 'admin' ? me.admin : may(t.need));
const goTo = l => el('a', {className: 'btn', href: '#' + l.hash, textContent: l.text});
function setupSteps() {
  const on = last.alerts.filter(p => p.on), named = Object.keys(names.radio).length + Object.keys(names.tg).length + Object.keys(names.mdc).length, analog = S.channels.some(c => c.mode === 'analog'), step = (t, text, hash, state) => ({t, text, hash, state});
  const texts = textOn(), pages = Object.keys(names.tones).length;
  return [step('Connect a receiver', 'Plug in the dongle and check that it is found.', 'settings/receivers', S.receivers.length && S.channels.some(c => state.channels?.[c.id]?.decoder === 'running') ? 'Working' : ''),
    step('Add your channels', S.channels.length ? S.channels.map(c => c.name).join(', ') : 'Enter the repeater output frequency and the type.', 'settings/channels', S.channels.length ? 'Done' : ''),
    step('Name your radios and talkgroups', 'Select a number to name it, or import a list.', 'radios', named ? named + ' named' : ''),
    step('Load encryption keys', 'Only if your channels use encryption.', 'settings/keys', keys.length ? keys.length + ' loaded' : 'If needed'),
    step('Name your paging tones', analog ? 'Quick Call II pairs, and who gets a message for each.' : 'Quick Call II pairs. They need an analog channel.', 'settings/tones', pages ? pages + ' named' : 'If needed'),
    step('Choose where alerts go', 'Chat, phone or email, for emergencies, pages and more.', 'settings/alerts', on.length ? on.length + ' on' : ''),
    step('Turn on transcripts', 'Read and search what was said.', 'settings/transcripts', texts ? 'On' : 'If wanted'),
    step('Add other people', 'Each gets a sign-in and a role.', 'settings/people', last.users.length > 1 ? last.users.length + ' users' : 'If wanted'),
    step('Make a backup', 'Keep it somewhere other than this computer.', 'settings/updates', last.backup ? 'Last ' + when(last.backup) : '')];
}
function openHelp(want) {
  const topic = t => {
    const d = el('details', {className: 'topic', id: 'help-' + t.id, open: t.id === want}, el('summary', {textContent: t.q}), ...(t.steps ? [el('ol', {}, ...t.steps.map(x => el('li', {textContent: x})))] : []), ...(t.text || []).map(x => el('p', {textContent: x})), ...(t.after ? [el('p', {textContent: t.after})] : []), el('div', {className: 'row'}, ...t.links.map(goTo)));
    return d;
  };
  const shown = HELP.filter((t, i) => t.group ? HELP.slice(i + 1, (n => n < 0 ? undefined : n)(HELP.findIndex((x, k) => k > i && x.group))).some(mayRead) : mayRead(t));
  const topics = el('div', {className: 'card topics'}, el('h2', {textContent: 'Questions'}), el('div', {className: 'items'}, ...shown.map(t => t.group ? el('h3', {textContent: t.group}) : topic(t))));
  const setup = me.admin ? [el('div', {className: 'card'}, el('h2', {textContent: 'Set up ConvWatch'}), el('p', {textContent: 'From top to bottom. Each line opens the page where you do it.'}),
    el('ol', {className: 'setup'}, ...setupSteps().map(s => el('li', {className: 'item'}, el('div', {}, el('b', {textContent: s.t}), el('small', {textContent: s.text})), el('span', {className: 'state' + (s.state && !s.state.startsWith('If ') ? ' done' : ''), textContent: s.state || 'Not yet'}), el('div', {className: 'row'}, goTo(link(s.hash, 'Open')))))))] : [];
  $('#p-help').replaceChildren(...setup, topics);
  if (want) setTimeout(() => $('#help-' + CSS.escape(want))?.scrollIntoView({block: 'start'}), 50);
}
for (const t of HELP) if (t.cat) document.querySelector(`.panes>[data-cat=${t.cat}] :not(#task)>h2, .panes>[data-cat=${t.cat}] .head>h2`)?.append(el('a', {className: 'helplink', href: '#help/' + t.id, textContent: 'Help'}));
