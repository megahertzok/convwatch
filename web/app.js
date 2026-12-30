'use strict';
const $ = s => document.querySelector(s);
const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const icon = n => { const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), u = document.createElementNS('http://www.w3.org/2000/svg', 'use'); s.setAttribute('class', 'i'); s.setAttribute('aria-hidden', 'true'); u.setAttribute('href', '#i-' + n); s.append(u); return s; };
const swap = (a, b) => el('span', {className: 'swap'}, icon(a), icon(b));
const hex = (n, w) => n.toString(16).toUpperCase().padStart(w, '0');
let S = {channels: []}, me = {perms: []}, names = {radio: {}, tg: {}, status: {}, mdc: {}, tones: {}}, keys = [], state = {channels: {}, tuners: {}, alarms: []}, oldest = null, playingId = null, page = 'calls';
const may = p => me.admin || me.perms.includes(p), chanOf = id => S.channels.find(c => c.id === id), chanName = id => chanOf(id)?.name || 'Channel ' + id;

// Redrawing a button while someone is pressing it throws the click away, because the browser wants press and release on the same
// element. So nothing is redrawn between the two. Everything new on the page comes through api() or a live event, and both wait here.
let pressed = 0, waiters = [];
const release = () => { clearTimeout(pressed); pressed = 0; const w = waiters; waiters = []; for (const f of w) f(); };
const settled = () => pressed ? new Promise(r => waiters.push(r)) : null;
addEventListener('pointerdown', () => { clearTimeout(pressed); pressed = setTimeout(release, 4000); }, true);  // the limit is for a release nobody saw
addEventListener('pointerup', () => { if (pressed) { clearTimeout(pressed); pressed = setTimeout(release, 350); } }, true);  // on a phone the click comes a moment later
addEventListener('click', () => { if (pressed) { clearTimeout(pressed); pressed = setTimeout(release, 0); } }, true);
addEventListener('pointercancel', release, true); addEventListener('dragend', release, true);
async function api(path, body) {
  const r = await fetch('api/' + path, body ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : {});
  const d = await r.json().catch(() => ({error: 'The server sent an unreadable reply.'}));
  if (!body) await settled();
  if (r.status === 401) await showLogin();
  if (!r.ok) throw new Error(d.error || 'Request failed.');
  return d;
}
function toast(t) { $('#toast').textContent = t; clearTimeout(toast.t); toast.t = setTimeout(() => $('#toast').textContent = '', 3500); }
const guard = fn => (...a) => fn(...a).catch(e => toast(e.message));

// ---- formatting
const secs = ms => ms == null ? '' : ms < 60000 ? (ms / 1000).toFixed(1) + ' s' : Math.floor(ms / 60000) + ':' + String(Math.round(ms / 1000) % 60).padStart(2, '0');
const air = ms => { const m = Math.round(ms / 60000); return ms < 60000 ? Math.round(ms / 1000) + ' s' : m < 60 ? m + ' min' : (m / 60).toFixed(1) + ' h'; };
const when = t => { const d = new Date(t * 1000), day = d.toDateString() === new Date().toDateString(); return (day ? '' : d.toLocaleDateString([], {month: 'short', day: 'numeric'}) + ' ') + d.toLocaleTimeString([], {hour12: false}); };
const showId = (type, id) => type === 'mdc' ? hex(id, 4) : type === 'tones' ? (id >= 1e5 ? (Math.floor(id / 1e5) / 10).toFixed(1) + ' then ' : '') + (id % 1e5 / 10).toFixed(1) + ' Hz' : String(id);
// What the decoder calls CTCSS 100.0 and DCS D754N, in the words radio people use.
const toneName = t => !t ? 'No tone' : t.replace(/^CTCSS (.*)$/, 'PL $1').replace(/^DCS D(\d{3})N$/, 'DPL $1').replace(/^DCS D(\d{3})I$/, 'DPL $1 inverted');
const toneId = t => { const [a, b] = t.split('/').map(x => Math.round(x * 10)); return b ? a * 1e5 + b : a; };
const label = (type, id) => id ? names[type][id] || showId(type, id) : 'Unknown';
const srcType = c => c.proto === 'Analog' || c.kind === 'analog' ? 'mdc' : 'radio';
const keyName = k => keys.find(x => x.kid === hex(k || 0, 4))?.label || 'Key ' + hex(k || 0, 4);
const alg = a => ({0x84: 'AES-256', 0x81: 'DES-OFB', 0x9F: 'DES-XL', 0x83: '3DES', 0x85: 'AES-128', 0xAA: 'ADP', 0x21: 'RC4', 0x22: 'DES', 0x24: 'AES-128', 0x25: 'AES-256'})[a] || (a ? 'ALG ' + hex(a, 2) : 'Privacy');

// ---- appearance
function setLook(l) {  // the site's name and colors, plus the look this person picked (kept for the sign-in page too)
  l = {style: applyLook.last.style, ...l};
  applyLook(l); try { localStorage.setItem('look', JSON.stringify(l)); } catch {}
  document.querySelectorAll('.site').forEach(e => e.textContent = l.department || 'ConvWatch');
  document.querySelectorAll('.logo').forEach(e => { e.hidden = !l.logo; if (l.logo) e.src = 'logo?' + l.logo; });
  $('#logo-remove').hidden = !l.logo;
  setTitle.site = l.department || 'ConvWatch'; setTitle();
}
function setTitle() { document.title = (state.alarms?.length ? 'EMERGENCY | ' : setTitle.due ? 'Action needed | ' : '') + setTitle.site; }

// ---- names: every ID on screen is a button that opens this
function idButton(type, id, text) {
  if (!id && type !== 'status') return document.createTextNode(text || 'Unknown');
  const b = el('button', {className: 'id' + (names[type][id] ? '' : ' unnamed'), type: 'button', textContent: text || names[type][id] || showId(type, id)});
  if (!may('names')) { b.disabled = type === 'status' || type === 'tones'; b.onclick = guard(() => showCalls(type, id)); return b; }
  b.title = names[type][id] ? 'Change name' : 'Add a name';
  b.onclick = () => editName(type, id); return b;
}
function editName(type, id) {
  const d = $('#name-dialog'), f = d.querySelector('form');
  $('#name-title').textContent = ({radio: 'Radio ', tg: 'Talkgroup ', status: 'Status ', mdc: 'MDC radio ', tones: 'Tones '})[type] + showId(type, id);
  f.elements.name.value = names[type][id] || ''; f.querySelector('.err').textContent = '';
  $('#name-calls').hidden = type === 'status' || type === 'tones';
  $('#name-calls').onclick = guard(async () => { d.close(); await showCalls(type, id); });
  f.onsubmit = async e => {
    e.preventDefault();
    try {
      const name = f.elements.name.value.trim();
      await api('name', {type, id, name});
      if (name) names[type][id] = name; else delete names[type][id];
      d.close(); toast(name ? 'Name saved' : 'Name removed'); shown = Math.min(shown, 100); drawChannels(); await refresh();
    } catch (x) { f.querySelector('.err').textContent = x.message; }
  };
  d.showModal(); f.elements.name.select();
}
$('#name-cancel').onclick = () => $('#name-dialog').close();
async function showCalls(type, id) {
  await loadTalkgroupList();
  const f = $('#filters'); f.reset(); f.elements[type === 'tg' ? 'tg' : 'radio'].value = showId(type, id); f.oninput();
  if (page === 'calls') scrollTo(0, 0); else location.hash = 'calls';
}

// ---- live channels
let muted = new Set(); try { muted = new Set(JSON.parse(localStorage.getItem('muted-channels')) || []); } catch {}
function describe(c) {
  if (c.hidden) return {main: 'In use', sub: 'Your role does not include this call, ' + secs(c.ms)};
  const a = c.kind === 'analog';
  return {main: a ? c.src ? [idButton('mdc', c.src)] : ['Analog call'] : [idButton('radio', c.src), ' to ', idButton(c.kind === 'private' ? 'radio' : 'tg', c.tgt)],
    sub: [c.slot ? 'Slot ' + c.slot : '', c.emergency ? 'EMERGENCY' : '', a ? toneName(c.tone) : c.kind === 'private' ? 'Private call' : 'Group call',
      a ? '' : c.enc ? alg(c.alg) + (c.alg ? ', ' + keyName(c.kid) : '') + (c.have_key ? '' : ' (not loaded, audio muted)') : 'Clear', secs(c.ms)].filter(Boolean).join(', ') + (a && c.ms > 6e5 ? '. On without a break: a continuous broadcast, or interference. For interference, choose a fixed squelch level for this channel.' : '')};
}
const isPaused = c => c.paused === -1 || c.paused > Date.now() / 1000;
const resume = async c => { await api('channels/pause', {id: c.id, minutes: 0}); await init(); toast(c.name + ' is back on'); };
// What one channel is doing, in words: {rows: [{main, sub}], look: css class}
function channelState(c) {
  const s = state.channels[c.id] || {decoder: 'starting', calls: []}, t = state.tuners[c.receiver], hops = t && t.stops.length > 1;
  const one = (main, sub = '', look = '') => ({rows: [{main, sub}], look});
  if (isPaused(c)) return one('Paused', c.paused > 0 ? 'Back on at ' + when(c.paused) : 'Until someone resumes it', 'away');
  if (state.offline) return watchTask.busy ? one('Restarting ConvWatch', 'Part of the system task you started. This page reconnects by itself.') : one('Lost contact with the server', 'Reconnecting.', 'bad');
  if (state.paused && !state.channels[c.id]?.calls.length && s.decoder === 'off') return one('Paused', 'Someone is labeling the receivers under Settings. Monitoring starts again when they finish.');
  if (t?.error) return one('Receiver problem', t.error, 'bad');
  if (s.decoder === 'running' && s.calls.length) return {rows: s.calls.map(describe), look: s.calls.some(x => x.emergency) ? 'emerg' : s.calls.some(x => x.have_key || x.hidden) ? 'on' : 'nokey'};
  if (s.decoder === 'starting' || s.decoder === 'off') return one('Starting decoder');
  if (s.decoder !== 'running') return one('Decoder stopped', s.message, 'bad');
  if (s.modem === false) return one('Modem problem', s.modem_text, 'bad');
  if (t?.stuck.includes(c.id)) return one('Channel idle', 'A constant signal sits here, probably interference. Only something stronger will be heard.');
  if (hops && t.holding && !t.stops[t.stop].includes(c.id)) return one('Not listening right now', 'The receiver is following ' + t.stops[t.stop].map(chanName).join(', ') + '.', 'away');
  return one('Channel idle', hops ? 'Scanning' + (t.lap_ms ? `, checked about every ${(t.lap_ms / 1000).toFixed(2)} s` : '') : '');
}
function drawChannels() {
  const list = S.channels.filter(c => c.enabled), many = list.length > 1;
  document.querySelectorAll('.many').forEach(e => e.hidden = S.channels.length < 2);
  const tiles = list.map(c => {
    const s = state.channels[c.id] || {}, on = s.decoder === 'running' && !state.offline, {rows, look} = channelState(c);
    const meter = (l, v) => el('div', {}, el('dt', {textContent: l}), el('dd', {textContent: v ?? '–'}));
    const box = el('div', {className: ['channel', many ? 'small' : '', me.admin ? 'admin' : '', look].join(' ')},
      el('div', {className: 'who'}, el('span', {className: 'cname', textContent: c.name + ', ' + c.frequency_mhz.toFixed(4) + ' MHz'}), el('div', {className: 'chan-calls'}, ...rows.map(x => el('div', {}, el('b', {}, ...[x.main].flat()), el('span', {textContent: x.sub}))))),
      el('dl', {className: 'meters'}, meter('SNR', on && s.snr != null ? s.snr.toFixed(1) + ' dB' : null), ...(hears(c, 'p25') ? [meter('Voice errors', on && s.voice_errs != null ? s.voice_errs + ' /frame' : null)] : []), meter('Freq. offset', on && s.cfo != null ? s.cfo + ' Hz' : null)));
    if (me.admin) {
      const off = isPaused(c), b = el('button', {type: 'button', className: 'mute hold'}, icon(off ? 'play' : 'pause')); b.title = off ? 'Resume' : 'Pause'; b.setAttribute('aria-label', (off ? 'Resume ' : 'Pause ') + c.name);
      b.onclick = guard(async () => off ? resume(c) : pauseChannel(c)); box.append(b);
    }
    if (many && may('live')) {
      const m = el('button', {type: 'button', className: 'mute'}, icon(muted.has(c.id) ? 'mute' : 'sound')); m.setAttribute('aria-label', `Include ${c.name} in live audio`); m.setAttribute('aria-pressed', !muted.has(c.id));
      m.onclick = () => { muted.has(c.id) ? muted.delete(c.id) : muted.add(c.id); try { localStorage.setItem('muted-channels', JSON.stringify([...muted])); } catch {} drawChannels(); };
      box.append(m);
    }
    return box;
  });
  if (!tiles.length) tiles.push(el('div', {className: 'channel'}, el('div', {className: 'who'}, el('b', {textContent: 'Not set up yet'}), el('span', {textContent: me.admin ? 'Add a channel under Settings to start.' : 'The administrator has not given you a channel yet.'}))));
  $('#channels').className = many ? 'grid-many' : ''; $('#channels').replaceChildren(...tiles);
  $('#alarms').replaceChildren(...(state.alarms || []).map(a => el('div', {className: 'alarm'}, el('div', {}, el('b', {}, 'Emergency from ', idButton(a.type, a.src)),
    el('span', {textContent: [a.voice ? 'Voice call' : 'Alarm button, no voice', a.tgt ? label('tg', a.tgt) : '', S.channels.length > 1 ? chanName(a.chan) : '', when(a.at)].filter(Boolean).join(', ')})))));
  if (state.alarms?.length && may('alarms')) { const b = el('button', {textContent: state.alarms.length > 1 ? 'Clear all' : 'Clear'}); b.onclick = guard(() => api('alarm/clear', {})); $('#alarms').firstChild.append(b); }
  setTitle();
}
let es;
async function stateSoon() { if (stateSoon.on) return; stateSoon.on = true; await settled(); stateSoon.on = false; drawChannels(); if (page === 'settings') settingsState(); }
function connect() {
  es?.close(); es = new EventSource('api/live');
  es.onmessage = e => { const m = JSON.parse(e.data); if (m.t === 'state') { state = m.d; stateSoon(); } else if (m.t === 'settings') guard(init)(); else if (m.t === 'speech') { loadQueue.soon(); } else if (m.t === 'sealing') { if (me.admin && page === 'settings') { clearTimeout(init.soon); init.soon = setTimeout(guard(init), 1200); } } else later(); };
  es.onerror = () => { state = {...state, offline: true}; stateSoon(); if (es.readyState === 2) setTimeout(() => api('init').then(connect).catch(() => { if (!$('#app').hidden) setTimeout(connect, 4000); }), 3000); };
  es.onopen = () => later();
}
function later() { clearTimeout(later.t); later.t = setTimeout(guard(refresh), 300); }

// ---- calls
const query = extra => new URLSearchParams({...Object.fromEntries(new FormData($('#filters'))), ...extra});
function callRow(c) {
  const t = [];
  const tag = (txt, cls) => t.push(el('span', {className: 'tag ' + cls, textContent: txt}));
  
  const sig = c.kind === 'signal';
  if (c.emergency) tag(sig ? 'Emergency alarm' : 'Emergency', 't-emerg');
  if (!sig) tag(({group: 'Group', private: 'Private', phone: 'Phone', analog: 'Analog', data: 'Data', control: 'Signaling', voice: 'Voice'})[c.kind] || c.kind, 't-dim');
  if (c.enc) {
    const ok = c.has_audio || c.ms != null; tag((c.alg ? keyName(c.kid) : 'Basic privacy') + (ok ? '' : ', not decoded'), ok ? 't-ok' : 't-no');
    if (c.alg) t.at(-1).title = alg(c.alg) + ', key ID ' + hex(c.kid || 0, 4);
  }
  else if (!['data', 'control', 'analog', 'signal'].includes(c.kind)) tag('Clear', 't-dim');
  if (c.proto === 'DMR' && c.slot) tag('DMR slot ' + c.slot, 't-dim');
  const who = (type, id, extra) => { const n = names[type][id]; const td = el('td', {}, idButton(type, id)); const s = [n ? showId(type, id) : '', extra].filter(Boolean).join(', '); if (s) td.append(el('small', {textContent: s})); return td; };
  const act = el('td');
  if (S.channels.length > 1) tag(chanName(c.chan), 't-dim');
  if (shut(c) && may('recordings')) { const b = el('button', {className: 'play', disabled: true, title: 'Locked. An administrator has to unlock the encryption keys.'}, icon('key')); b.setAttribute('aria-label', 'Recording is locked'); act.append(b); }
  else if (c.has_audio && may('recordings')) { const on = c.id === playingId && !$('#audio').paused, b = el('button', {className: 'play'}, swap('play', 'stop')); b.setAttribute('aria-label', 'Play recording'); b.setAttribute('aria-pressed', on); b.onclick = guard(async () => c.id === playingId && !$('#audio').paused ? $('#audio').pause() : play(c, false, nextInTalkgroup)); act.append(b); }
  if (c.lat != null && may('locations')) { const b = el('button', {className: 'play pin'}, icon('pin')); b.setAttribute('aria-label', 'Show on map'); b.onclick = () => showOnMap(c); act.prepend(b); }
  if (may('keep') && c.has_audio || c.keep) act.append(star(c));
  for (const f of (c.flags || '').split(',').filter(Boolean)) tag(FLAGS[f] || f, 't-no');
  const type = el('td', {}, ...t);
  if (c.status != null) type.append(idButton('status', c.status, names.status[c.status] || 'Status ' + c.status));
  const note = c.status != null ? c.detail.replace(/^Status(, )?/, '') : sig && c.emergency ? 'Button press, no voice' : c.detail;
  if (c.sig === 'tones') type.append(idButton('tones', toneId(c.tone), names.tones[toneId(c.tone)] || c.detail));
  else if (note) type.append(sig && !c.emergency && c.status == null ? el('span', {textContent: note}) : el('small', {textContent: note}));
  if (c.text || c.morse) type.append(quote(c));
  const tr = el('tr', {className: c.id === playingId ? 'now' : ''}, el('td', {textContent: when(c.start)}), !c.src && srcType(c) === 'mdc' ? el('td', {textContent: c.morse ? 'Morse code' : 'No ID'}) : who(srcType(c), c.src, c.talker),
    srcType(c) === 'mdc' ? el('td', {textContent: c.kind === 'analog' ? toneName(c.tone) : ''}) : who(c.to_radio ? 'radio' : 'tg', c.tgt, c.nac != null ? 'NAC ' + hex(c.nac, 3) : c.cc != null ? 'Color code ' + c.cc : ''), type,
    el('td', {textContent: sig ? c.times > 1 ? 'Sent ' + c.times + ' times' : '' : secs(c.ms ?? (c.kind === 'data' || c.kind === 'control' ? null : (c.end - c.start) * 1000))}), act);
  tr.dataset.id = c.id; return tr;
}
let shown = 0, group;
const groupOf = {
  talkgroup: c => c.to_radio ? 'Private calls and messages' : c.kind === 'analog' ? 'Analog' : c.tgt ? 'Talkgroup ' + (names.tg[c.tgt] ? `${names.tg[c.tgt]} (${c.tgt})` : c.tgt) : 'No talkgroup',
  radio: c => c.src ? label(srcType(c), c.src) + (names[srcType(c)][c.src] ? ` (${showId(srcType(c), c.src)})` : '') : 'No radio ID'};
async function loadCalls(more) {
  const sort = $('#filters').sort.value, body = $('#calls');
  if (!more && shown > 100 && sort !== 'newest') return;  // do not reshuffle a long list someone is reading
  const rows = await api('calls?' + query(more ? sort === 'newest' ? {before: oldest} : {offset: shown} : {}));
  if (!more && shown > 100) {
    for (const c of rows.reverse()) { const old = body.querySelector(`tr[data-id="${c.id}"]`); old ? old.replaceWith(callRow(c)) : body.prepend(callRow(c)); }
  } else {
    if (!more) { shown = 0; group = null; }
    const out = [];
    for (const c of rows) {
      const g = groupOf[sort]?.(c);
      if (g && g !== group) { const th = el('th', {textContent: g, colSpan: 6}); th.scope = 'rowgroup'; out.push(el('tr', {className: 'group'}, th)); group = g; }
      out.push(callRow(c));
    }
    more ? body.append(...out) : body.replaceChildren(...out);
    shown += rows.length; if (rows.length) oldest = Math.min(...rows.map(c => c.id));
    $('#more').hidden = rows.length < 100;
  }
  wordsArrived(rows); const none = !body.children.length, f = query(); f.delete('sort');
  $('#calls-empty').hidden = !none;
  $('#calls-empty').textContent = [...f.values()].some(Boolean) ? 'No calls match these filters.' : me.admin && !S.channels.length ? 'Nothing is being monitored yet. Add a channel under Settings.' : 'No calls yet. They appear here as soon as someone keys up.';
}
async function loadTalkgroupList() {
  const rows = (await api('talkgroups')).sort((a, b) => a.id - b.id);
  for (const s of document.querySelectorAll('.f-tg')) {
    const keep = s.value, is = JSON.stringify(rows.map(t => [t.id, names.tg[t.id]])); if (s.dataset.is === is) continue;  // replacing the list would close it while it is open
    s.dataset.is = is; s.replaceChildren(el('option', {value: '', textContent: 'All talkgroups'}), ...rows.map(t => el('option', {value: t.id, textContent: names.tg[t.id] ? `${names.tg[t.id]} (${t.id})` : t.id})));
    s.value = keep; if (s.selectedIndex < 0) s.value = '';
  }
  return rows;
}
function fillChannels() {
  for (const s of document.querySelectorAll('.f-chan')) {
    const keep = s.value;
    s.replaceChildren(...('every' in s.dataset ? [] : [el('option', {value: '', textContent: 'All channels'})]), ...S.channels.map(c => el('option', {value: c.id, textContent: c.name})));
    s.value = keep; if (s.selectedIndex < 0) s.selectedIndex = 0;
  }
}
async function loadStats() {
  const s = await api('stats'), max = Math.max(1, ...s.hours.map(h => h[1]));
  const stat = (v, l) => el('div', {className: 'stat'}, el('b', {textContent: v}), el('span', {textContent: l}));
  const bars = el('div', {className: 'bars'}, ...s.hours.map(([h, n]) => { const i = el('i', {title: new Date(h * 1000).getHours() + ':00, ' + n + ' calls', className: n ? '' : 'z'}); i.style.height = n / max * 100 + '%'; return i; }));
  bars.setAttribute('role', 'img'); bars.setAttribute('aria-label', 'Calls per hour, last 24 hours. Busiest hour: ' + (max === 1 && !s.calls ? 0 : max));
  $('#stats').replaceChildren(stat(s.calls, 'calls today'), stat(air(s.ms), 'recorded today'), stat(s.radios, 'radios today'), ...(s.emergencies ? [stat(s.emergencies, 'emergency calls')] : []),
    el('div', {className: 'hours'}, bars, el('span', {textContent: 'Calls per hour, last 24 hours'})));
  $('#muted').hidden = !s.muted;
  if (s.muted) $('#muted').textContent = (s.muted > 1 ? `${s.muted} calls today could not be decoded and are` : '1 call today could not be decoded and is') + ' left out. To see them, choose Not decoded under Type.';
  if (!me.admin) return;
  $('#used').style.width = Math.min(100, s.used / 1e9 / S.max_gb * 100) + '%';
  $('#usage').textContent = `Using ${(s.used / 1e9).toFixed(2)} GB. ${(s.free / 1e9).toFixed(1)} GB free on the disk. ${s.kept ? `Kept forever: ${(s.kept / 1e9).toFixed(2)} GB. ` : ''}The oldest recordings go first when the limit is reached.`;
}
// One player for everything. With a queue (the Playback page) it moves on by itself.
const blobs = new Map();
const shut = c => !!c.sealed && !!last?.locked;  // a recording that waits for the passphrase
let wantClean = true; try { wantClean = localStorage.getItem('original') !== '1'; } catch {}  // where a cleaned copy exists
const cleanNow = c => !!c.cleaned && wantClean;
function audioUrl(c) {  // fetched ahead so the next transmission starts at once
  const id = c.id + (cleanNow(c) ? '?clean' : '');
  if (!blobs.has(id)) {
    const got = fetch('api/audio/' + id).then(async r => { if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'That recording is gone.'); return URL.createObjectURL(await r.blob()); });
    got.catch(() => blobs.delete(id)); blobs.set(id, got);
    if (blobs.size > 6) { const old = blobs.keys().next().value; blobs.get(old).then(u => URL.revokeObjectURL(u)).catch(() => {}); blobs.delete(old); }
  }
  return blobs.get(id);
}
let playingCall = null, follow = null;  // follow: finds the call to play after this one
const chain = $('#chain'); try { chain.checked = localStorage.getItem('chain') === '1'; } catch {}
chain.onchange = () => { try { localStorage.setItem('chain', chain.checked ? '1' : '0'); } catch {} if (playingCall && follow === nextInTalkgroup) $('#pl-next').hidden = !chain.checked; };
const nextInTalkgroup = async c => chain.checked ? (await api('next?id=' + c.id)).call : null;
async function playOn() {
  let c = playingCall; const f = follow; if (!f || !c) return;
  for (;;) {
    const was = c; c = await f(was); if (follow !== f || playingCall?.id !== was.id) return;  // someone picked another one meanwhile
    if (!c) { if (f !== nextInTalkgroup || chain.checked) toast('That was the last one.'); return; }
    try { return await play(c, false, f); } catch {}  // a missing file must not end the show
  }
}
$('#audio').addEventListener('ended', () => { if (follow) guard(playOn)(); });
async function play(c, queued, next) {
  if (!queued) stopQueue();
  follow = next || null;
  playingId = c.id; playingCall = c; $('#player').hidden = false;
  $('#pl-prev').hidden = !queued; $('#pl-next').hidden = !(queued || next && (next !== nextInTalkgroup || chain.checked)); $('#pl-from').hidden = !!queued;
  $('#playing').textContent = (c.src ? label(srcType(c), c.src) : c.morse ? 'Morse code' : 'Analog call') + (c.tgt ? ' to ' + label(c.to_radio ? 'radio' : 'tg', c.tgt) : '') + ', ' + when(c.start);
  drawClean(c); guard(showWords)(c);
  const a = $('#audio'), u = await audioUrl(c); if (playingId !== c.id) return;
  a.src = u; a.defaultPlaybackRate = a.playbackRate = queued ? +$('#pb-speed').value : 1;
  await a.play().catch(e => { if (e.name === 'NotAllowedError') toast('Press play to start. The browser did not let it start by itself.'); });
  mark();
}
function drawClean(c) {
  const b = $('#pl-clean'), on = cleanNow(c); b.hidden = !c.cleaned; b.textContent = on ? 'Cleaned' : 'Original'; b.classList.toggle('lit', on); b.title = on ? 'Playing with the noise turned down. Select to hear the original.' : 'Playing the original. Select to turn the noise down.';
  $('#pl-down').href = `api/audio/${c.id}?download${on ? '&clean' : ''}`;
}
$('#pl-clean').onclick = guard(async () => {  // same moment, other copy
  const c = playingCall, a = $('#audio'), at = a.currentTime, on = !a.paused, speed = a.playbackRate; wantClean = !wantClean; try { localStorage.setItem('original', wantClean ? '0' : '1'); } catch {}
  drawClean(c); const u = await audioUrl(c); if (playingCall !== c) return; a.src = u; a.defaultPlaybackRate = a.playbackRate = speed; a.currentTime = at; if (on) await a.play(); mark();
});
function mark() {
  const on = !$('#audio').paused;
  document.querySelectorAll('#calls tr').forEach(r => { const mine = +r.dataset.id === playingId; r.classList.toggle('now', mine); r.querySelector('.play:not(.pin)')?.setAttribute('aria-pressed', mine && on); });
  markQueue();
}
for (const e of ['play', 'pause', 'ended']) $('#audio').addEventListener(e, mark);

const keyText = k => k ? k.split(',').map(Number).sort((a, b) => a - b).map(n => n < 0 ? 'Clear' : keyName(n)).join(', ') : '';

// ---- radios and talkgroups
async function loadNames(kind) {
  const type = kind === 'radios' ? 'radio' : 'tg', body = $('#' + kind), gone = type === 'radio' && $('#radio-tools').show.value === 'removed';
  let rows = await api(kind + (gone ? '?show=removed' : '')); if (type === 'radio') { rows = radioFilter(rows); drawPicked(); }
  if (body.contains(document.activeElement) && document.activeElement.type !== 'checkbox') return;
  const cell = (l, v) => { const t = el('td', {textContent: v}); t.dataset.l = l; return t; };
  body.replaceChildren(...rows.map(r => {
    const i = el('input', {value: names[r.type][r.id] || '', maxLength: 60, placeholder: r.talker || 'Add a name', disabled: !may('names')});
    i.setAttribute('aria-label', 'Name for ' + showId(r.type, r.id));
    i.onkeydown = e => { if (e.key === 'Enter') i.blur(); };
    i.onchange = guard(async () => { await api('name', {type: r.type, id: r.id, name: i.value}); names[r.type][r.id] = i.value.trim(); drawChannels(); toast('Name saved'); });
    const b = el('button', {textContent: 'Show calls'}), show = el('td', {}, b), id = showId(r.type, r.id) + (r.type === 'mdc' ? ' (MDC)' : ''); b.disabled = !r.last;
    b.onclick = guard(() => showCalls(r.type, r.id));
    return el('tr', {}, type === 'radio' && may('names') ? el('td', {}, el('label', {className: 'pick'}, pickBox(r), id, ...(r.forever ? [el('small', {textContent: 'for good'})] : []))) : el('td', {textContent: id}), el('td', {}, i), cell('Calls', r.calls), cell('Airtime', air(r.ms)), ...(type === 'tg' ? [cell('Radios', r.radios || 0), cell('Encryption', keyText(r.keys))] : []), cell('Last', r.last ? when(r.last) : 'Never'), ...(type === 'radio' ? [cell('First', r.first ? when(r.first) : '')] : []), show);
  }));
  const none = $('#' + kind + '-empty'); none.hidden = rows.length > 0;
  if (type === 'radio') none.textContent = gone ? 'No radio IDs have been removed.' : $('#radio-tools').find.value || $('#radio-tools').show.value ? 'No radios match.' : 'No radio IDs heard or named yet.';
}
async function refresh() {
  if (page === 'calls') await Promise.all([loadCalls(), loadStats(), loadTalkgroupList()]);
  else if (page === 'map') await loadMap();
  else if (page === 'playback') await loadTimeline();
  else if (page === 'reports') { if (!loadReport.at || Date.now() - loadReport.at > 60000 || !$('#rep-body').children.length) { loadReport.at = Date.now(); await loadReport(); } }
  else if (page === 'incidents') await loadIncidents();
  else if (page === 'settings') await refreshSettings();
  else await loadNames(page);
}

document.querySelectorAll('.addname').forEach(f => {
  const err = f.querySelector('.err'), type = f.dataset.type, kind = type === 'radio' ? 'radios' : 'talkgroups';
  const done = async t => { names = (await api('init')).names; await loadNames(kind); drawChannels(); toast(t); };
  f.onsubmit = async e => { e.preventDefault(); err.textContent = ''; try { const kindOf = f.elements.kind?.value || type; await api('name', {type: kindOf, id: kindOf === 'mdc' ? parseInt(f.elements.id.value, 16) || 0 : f.elements.id.value, name: f.elements.name.value}); f.reset(); f.elements.id.focus(); await done('Name saved'); } catch (x) { err.textContent = x.message; } };
  const file = f.querySelector('[type=file]');
  file.onchange = async () => { err.textContent = ''; try { const r = await api('names/import', {type: f.elements.kind?.value || type, csv: await file.files[0].text()}); await done(`${r.added} names imported` + (r.skipped ? `, ${r.skipped} lines skipped` : '')); } catch (x) { err.textContent = x.message; } file.value = ''; };
});

// ---- map: the last position of every radio, and the trail of the one you select
const MAP0 = {trail: 'picked', line: true, flow: !matchMedia('(prefers-reduced-motion:reduce)').matches, dots: true, times: false, fade: true, tags: true, gap: '15', size: '1'};
let map, dots, focus, picked = '', mo = {...MAP0}, trails = new Map(), rider, riding = 0;
try { mo = {...MAP0, ...JSON.parse(localStorage.getItem('map') || '{}')}; } catch {}
const radioKey = c => srcType(c) + c.src;
function showOnMap(c) { focus = c; picked = radioKey(c); const h = Math.ceil((Date.now() / 1000 - c.start) / 3600), s = $('#map-filters').hours; for (const o of s.options) if (+o.value >= h) { if (+s.value < h) s.value = o.value; break; } location.hash = 'map'; }
// Positions within about 10 m of each other are one stop, with a first and a last time.
function stopsOf(calls) {
  const out = [];
  for (const c of calls) { const p = out.at(-1); if (p && L.latLng(p.c.lat, p.c.lon).distanceTo([c.lat, c.lon]) < 10) { p.c = {...c, emergency: p.c.emergency || c.emergency}; p.to = c.start; p.n++; p.ids.add(c.id); } else out.push({c, from: c.start, to: c.start, n: 1, ids: new Set([c.id])}); }
  return out;
}
const legsOf = stops => { const gap = +mo.gap * 60, legs = [], jumps = []; stops.forEach((s, i) => { if (!i) return void legs.push([s]); if (gap && s.from - stops[i - 1].to > gap) { jumps.push([stops[i - 1], s]); legs.push([s]); } else legs.at(-1).push(s); }); return {legs, jumps}; };
const ll = s => [s.c.lat, s.c.lon];
async function loadMap() {
  if (!map) {
    map = L.map('map', {zoomControl: true, attributionControl: true}).setView([39, -97], 4);
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'}).addTo(map);
    dots = L.layerGroup().addTo(map); map.on('zoomend', () => arrows());
    map.on('popupopen', () => loadMap.open = true).on('popupclose', () => loadMap.open = false);
  }
  map.invalidateSize();
  const rows = await api('locations?hours=' + $('#map-filters').hours.value); if (page !== 'map') return;
  if ((riding || map.getContainer().contains(document.activeElement) && loadMap.open) && !focus) return;  // leave a replay or an open popup alone
  const same = JSON.stringify(rows); if (same === loadMap.same && !focus) return; loadMap.same = same; loadMap.rows = rows; drawMap();
}
function drawMap() {
  const rows = loadMap.rows || [], css = n => getComputedStyle(document.documentElement).getPropertyValue(n).trim(), size = +mo.size; stopRide(); dots.clearLayers(); trails = new Map(); let target;
  for (const c of [...rows].reverse()) { const k = radioKey(c); trails.has(k) ? trails.get(k).push(c) : trails.set(k, [c]); }
  if (!trails.has(picked)) picked = '';
  const pick = $('#map-pick'); pick.replaceChildren(el('option', {value: '', textContent: 'All radios'}), ...[...trails].map(([k, l]) => [k, label(srcType(l[0]), l[0].src)]).sort((a, b) => a[1].localeCompare(b[1])).map(([value, textContent]) => el('option', {value, textContent}))); pick.value = picked;
  const popup = (m, s) => m.bindPopup(() => {
    const c = s.c, d = el('div', {className: 'pop'}, idButton(srcType(c), c.src), el('span', {textContent: (s.n > 1 ? `${when(s.from)} to ${when(s.to)}, ${s.n} positions` : when(c.start)) + (c.tgt ? ', to ' + label(c.to_radio ? 'radio' : 'tg', c.tgt) : '')}), el('span', {textContent: c.lat.toFixed(5) + ', ' + c.lon.toFixed(5)}));
    if (c.has_audio && may('recordings')) { const b = el('button', {textContent: 'Play'}); b.prepend(icon('play')); b.onclick = guard(() => play(c)); d.append(b); }
    const k = radioKey(c); if (k !== picked && trails.get(k).length > 1 && mo.trail === 'picked') { const b = el('button', {textContent: 'Show its trail'}); b.onclick = () => choose(k); d.append(b); }
    return d;
  });
  for (const [k, calls] of [...trails].sort((a, b) => (a[0] === picked) - (b[0] === picked))) {
    const stops = stopsOf(calls), end = stops.at(-1), mine = k === picked, off = picked && !mine, color = end.c.emergency ? css('--bad') : css('--ok'), blue = css('--blue');
    if (stops.length > 1 && (mo.trail === 'all' && !off || mo.trail === 'picked' && mine)) {
      const old = i => mo.fade ? .25 + .75 * i / (stops.length - 1) : 1;
      if (mo.line) {
        const {legs, jumps} = legsOf(stops); let at = 0;
        for (const j of jumps) L.polyline(j.map(ll), {color: blue, weight: 3, opacity: .6, dashArray: '2 8', interactive: false}).addTo(dots);
        for (const leg of legs) { for (let i = 1; i < leg.length; i++) L.polyline([ll(leg[i - 1]), ll(leg[i])], {color: blue, weight: 4, opacity: .25 + .5 * old(at + i), interactive: false}).addTo(dots); at += leg.length; }
        if (mo.flow) L.polyline(stops.map(ll), {color: '#fff', weight: 2.5, opacity: .95, className: 'flow', interactive: false}).addTo(dots);  // across the breaks too: calls are often far apart
      }
      stops.slice(0, -1).forEach((s, i) => {
        const hit = focus && s.ids.has(focus.id); if (!mo.dots && !hit) return;
        const m = L.circleMarker(ll(s), {radius: 5 * size, color: s.c.emergency ? css('--bad') : blue, weight: 2, opacity: old(i), fillColor: s.c.emergency ? css('--bad') : blue, fillOpacity: .5 * old(i)}).addTo(dots); popup(m, s);
        if (mo.times) m.bindTooltip(new Date(s.to * 1000).toLocaleTimeString([], {hour12: false, hour: '2-digit', minute: '2-digit'}), {permanent: true, direction: 'right', offset: [6, 0], className: 'when'});
        if (hit && mine) target = m;
      });
    }
    const m = L.circleMarker(ll(end), {radius: 9 * size, color, weight: 2, opacity: off ? .45 : 1, fillColor: color, fillOpacity: off ? .3 : .85}).addTo(dots); popup(m, end);
    if (mo.tags) m.bindTooltip(label(srcType(end.c), end.c.src), {permanent: trails.size <= 25 || mine, direction: 'top', offset: [0, -8]});
    m.on('click', () => { if (mo.trail === 'picked' && picked !== k && calls.length > 1) choose(k); });
    if (focus && mine && !target) target = m;
  }
  arrows(); drawReplay();
  const view = $('#map-filters').hours.value + '|' + picked, frame = picked ? trails.get(picked) : rows;
  if (target) { map.setView(target.getLatLng(), Math.max(map.getZoom(), 15)); target.openPopup(); }
  else if (frame.length && loadMap.view !== view) map.fitBounds(L.latLngBounds(frame.map(c => [c.lat, c.lon])).pad(.2), {maxZoom: 15});
  focus = null; loadMap.view = rows.length ? view : null;
  const n = picked ? trails.get(picked).length : rows.length, still = picked && mo.trail !== 'off' && stopsOf(trails.get(picked)).length < 2;
  $('#map-note').textContent = n ? `${n} position${n > 1 ? 's' : ''} from ${picked ? label(srcType(trails.get(picked)[0]), trails.get(picked)[0].src) : trails.size + ' radio' + (trails.size > 1 ? 's' : '')}` + (still ? n > 1 ? ', all in the same spot, so there is no trail' : '. A trail needs at least two' : '') : 'No positions in this time range.';
}
// Small arrows say which way it went, also in a printout and for people who turned animations off.
let arrowLayer;
function arrows() {
  arrowLayer?.remove(); arrowLayer = L.layerGroup(); if (!mo.line || mo.trail === 'off') return;
  for (const [k, calls] of trails) {
    if (mo.trail === 'picked' ? k !== picked : picked && k !== picked) continue;
    const stops = stopsOf(calls); let gone = 30;  // pixels since the last arrow
    for (let i = 1; i < stops.length; i++) {
      const a = map.latLngToLayerPoint(ll(stops[i - 1])), b = map.latLngToLayerPoint(ll(stops[i])), long = a.distanceTo(b); gone += long; if (gone < 60 || long < 12) continue; gone = 0;
      const turn = Math.atan2(b.y - a.y, b.x - a.x) * 180 / Math.PI, i_ = el('i'); i_.style.transform = `rotate(${turn}deg)`;
      L.marker(map.layerPointToLatLng(a.add(b).divideBy(2)), {icon: L.divIcon({className: 'arrow', html: i_, iconSize: [14, 14]}), interactive: false, keyboard: false}).addTo(arrowLayer);
    }
  }
  arrowLayer.addTo(map);
}
function choose(k) { picked = k; loadMap.view = null; map.closePopup(); drawMap(); }
$('#map-pick').onchange = e => choose(e.target.value);
// Replay: the route squeezed into about ten seconds. Time spent standing still or silent is shortened.
let way = [];
function drawReplay() {
  const stops = picked && mo.trail !== 'off' ? stopsOf(trails.get(picked)) : []; $('#replay').hidden = stops.length < 2; way = [];
  if (stops.length < 2) return;
  let t = 0; stops.forEach((s, i) => { if (i) t += .3 + Math.min(600, s.from - stops[i - 1].to) / 100 + Math.min(2000, L.latLng(ll(stops[i - 1])).distanceTo(ll(s))) / 1000; way.push({s, t}); });
  for (const r of way) r.t /= t;
  $('#rp-at').value = 1000; $('#rp-time').textContent = `${when(stops[0].from)} to ${when(stops.at(-1).to)}`;
}
function rideTo(f) {
  const i = Math.max(1, way.findIndex(r => r.t >= f)), a = way[i - 1], b = way[i] || way.at(-1), g = b.t > a.t ? Math.min(1, Math.max(0, (f - a.t) / (b.t - a.t))) : 1;
  const at = [a.s.c.lat + (b.s.c.lat - a.s.c.lat) * g, a.s.c.lon + (b.s.c.lon - a.s.c.lon) * g];
  if (!rider) rider = L.circleMarker(at, {radius: 11, color: '#fff', weight: 3, fillColor: getComputedStyle(document.documentElement).getPropertyValue('--warn').trim(), fillOpacity: 1, interactive: false}).addTo(map); else rider.setLatLng(at);
  if (!map.getBounds().contains(at)) map.panTo(at);
  $('#rp-time').textContent = when(a.s.to + (b.s.from - a.s.to) * g); $('#rp-at').value = f * 1000;
}
function stopRide() { cancelAnimationFrame(riding); riding = 0; rider?.remove(); rider = null; $('#rp-go').replaceChildren(icon('play')); }
$('#rp-go').onclick = () => {
  if (riding) return stopRide(), drawReplay();
  const long = Math.min(24000, Math.max(5000, way.length * 700)); let f0 = +$('#rp-at').value / 1000; if (f0 >= 1) f0 = 0; const t0 = performance.now() - f0 * long; $('#rp-go').replaceChildren(icon('pause'));
  const tick = now => { const f = Math.min(1, (now - t0) / long); rideTo(f); if (f < 1) riding = requestAnimationFrame(tick); else { stopRide(); drawReplay(); } }; riding = requestAnimationFrame(tick);
};
$('#rp-at').oninput = e => { cancelAnimationFrame(riding); riding = 0; $('#rp-go').replaceChildren(icon('play')); rideTo(e.target.value / 1000); };
const mapOpts = () => { for (const e of document.querySelectorAll('[data-o]')) e.type === 'checkbox' ? e.checked = mo[e.dataset.o] : e.value = mo[e.dataset.o]; };
for (const e of document.querySelectorAll('[data-o]')) e.onchange = () => { mo[e.dataset.o] = e.type === 'checkbox' ? e.checked : e.value; try { localStorage.setItem('map', JSON.stringify(mo)); } catch {} drawMap(); };
$('#map-reset').onclick = () => { mo = {...MAP0}; try { localStorage.removeItem('map'); } catch {} mapOpts(); drawMap(); }; mapOpts();
document.addEventListener('click', e => { if (!e.target.closest('#map-opts')) $('#map-opts').open = false; });
$('#map-filters').hours.onchange = () => { stopRide(); loadMap.open = false; later(); };
$('#map-filters').onsubmit = e => e.preventDefault();

// ---- live audio: frames of channel, slot, length, then 8 kHz mono PCM. Each channel is timed by itself and the browser mixes them.
let ctx, stopListen;
async function listen() {
  if (stopListen) return stopListen();
  const abort = new AbortController(), btn = $('#listen'), at = {};
  ctx = new AudioContext(); let tail = new Uint8Array(0);
  stopListen = () => { abort.abort(); ctx.close(); stopListen = null; btn.querySelector('.txt').textContent = 'Listen live'; btn.setAttribute('aria-pressed', 'false'); };
  btn.querySelector('.txt').textContent = 'Stop listening'; btn.setAttribute('aria-pressed', 'true');
  try {
    const r = (await fetch('api/listen', {signal: abort.signal})).body.getReader();
    for (;;) {
      const {done, value} = await r.read(); if (done) break;
      const b = new Uint8Array(tail.length + value.length); b.set(tail); b.set(value, tail.length);
      let i = 0;
      while (b.length - i >= 4) {
        const bytes = b[i + 2] | b[i + 3] << 8, chan = b[i], key = chan + '-' + b[i + 1]; if (b.length - i < 4 + bytes) break;
        const n = bytes >> 1, v = new DataView(b.buffer, i + 4, bytes); i += 4 + bytes;
        if (!n || muted.has(chan)) continue;
        const buf = ctx.createBuffer(1, n, 8000), out = buf.getChannelData(0);
        for (let k = 0; k < n; k++) out[k] = v.getInt16(k * 2, true) / 32768;
        if (!at[key] || at[key] < ctx.currentTime || at[key] > ctx.currentTime + 2) at[key] = ctx.currentTime + 0.2;
        const s = ctx.createBufferSource(); s.buffer = buf; s.connect(ctx.destination); s.start(at[key]); at[key] += n / 8000;
      }
      tail = b.slice(i);
    }
    throw new Error('ended');
  } catch (e) { if (stopListen && !abort.signal.aborted) { stopListen(); toast('Live audio stopped. Select Listen live to reconnect.'); } }
}

$('#filters').oninput = () => { shown = 0; $('#export').href = 'api/calls.csv?' + query(); later(); };
$('#filters').onsubmit = e => e.preventDefault();
$('#more').onclick = guard(() => loadCalls(true));
$('#listen').onclick = guard(async () => listen());
$('#closeplayer').onclick = () => { stopQueue(); follow = null; $('#audio').pause(); $('#player').hidden = true; playingId = null; mark(); };

// ---- shell
const PAGES = {calls: null, playback: 'recordings', radios: null, talkgroups: null, map: 'locations', incidents: 'incidents', reports: null, settings: null, help: null};
function route() {
  const [p, sub] = location.hash.slice(1).split('/');
  page = p in PAGES && (!PAGES[p] || may(PAGES[p])) ? p : 'calls';
  for (const n of Object.keys(PAGES)) $('#p-' + n).hidden = n !== page;
  document.querySelectorAll('nav[aria-label=Pages] a').forEach(a => {
    const need = PAGES[a.hash.slice(1)], here = a.hash === '#' + page; a.hidden = !!need && !may(need);
    here ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'); if (here) $('#title').textContent = a.textContent.trim(); if (here) a.parentElement.scrollLeft = a.offsetLeft - 60;
  });
  $('#channels').hidden = ['map', 'settings', 'playback', 'reports', 'incidents', 'help'].includes(page);
  openIncident.id = page === 'incidents' && /^\d+$/.test(sub || '') ? +sub : 0;
  if (page === 'settings') openSettings(sub); else if (page === 'help') openHelp(sub); else guard(refresh)();
}
window.onhashchange = () => { route(); scrollTo(0, 0); };
// The player floats over the page. Keep that much room under everything, however tall its transcript makes it.
const dock = () => document.documentElement.style.setProperty('--dock', $('#player').offsetHeight ? $('#player').offsetHeight + 24 + 'px' : '0px');
new ResizeObserver(dock).observe($('#player'));
const b64 = b => btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=/g, '');
const unb64 = s => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0));
let enroll = (location.hash.match(/^#enroll=([\w-]+)$/) || [])[1];
if (enroll) history.replaceState(null, '', '/');
async function showLogin() {
  es?.close(); $('#app').hidden = true;
  const {public: pub, look} = await (await fetch('api/signin')).json(); setLook(look);
  $(pub ? '#passkey' : '#login').hidden = false;
  if (!pub) return $('#login').username.focus();
  $('#pk-label').hidden = !enroll; $('#code-form').hidden = !!enroll; $('#pk-go span').textContent = enroll ? 'Create passkey' : 'Sign in with a passkey';
}
async function createPasskey(token, name) {
  if (!window.PublicKeyCredential) throw new Error('This browser does not support passkeys.');
  const o = await api('passkey/options', {token});
  const c = await navigator.credentials.create({publicKey: {challenge: unb64(o.challenge), rp: {id: o.rp, name: 'ConvWatch'}, user: {id: crypto.getRandomValues(new Uint8Array(16)), name: o.user, displayName: o.user},
    pubKeyCredParams: [-7, -8, -257].map(alg => ({type: 'public-key', alg})), authenticatorSelection: {residentKey: 'required', userVerification: 'required'}, attestation: 'none'}});
  await api('passkey/register', {token, name, client: b64(c.response.clientDataJSON), attestation: b64(c.response.attestationObject)});
}
const pkError = e => e.name === 'NotAllowedError' ? 'The passkey request was cancelled or timed out.' : e.message;
const enter = async () => { await init(); connect(); route(); };
$('#pk-go').onclick = async () => {
  const err = $('#passkey .err'); err.textContent = '';
  try {
    if (enroll) { await createPasskey(enroll, $('#pk-name').value); enroll = null; await showLogin(); $('#passkey .err').textContent = 'Passkey created. Now sign in with it.'; return; }
    if (!window.PublicKeyCredential) throw new Error('This browser does not support passkeys.');
    const o = await api('passkey/options', {}), c = await navigator.credentials.get({publicKey: {challenge: unb64(o.challenge), rpId: o.rp, userVerification: 'required'}});
    await api('passkey/login', {id: c.id, client: b64(c.response.clientDataJSON), auth: b64(c.response.authenticatorData), signature: b64(c.response.signature)});
    await enter();
  } catch (e) { err.textContent = pkError(e); }
};
$('#code-form').onsubmit = async e => { e.preventDefault(); const f = e.target, err = $('#passkey .err'); err.textContent = ''; try { await api('code', {code: f.code.value}); f.reset(); await enter(); } catch (x) { err.textContent = x.message; } };
$('#offer-yes').onclick = async () => { try { await createPasskey((await api('passkeys/self', {})).token, ''); $('#offer').hidden = true; await init(); toast('Passkey saved. Use it next time you sign in here.'); } catch (e) { toast(pkError(e)); } };
$('#offer-no').onclick = () => $('#offer').hidden = true;
async function init() {
  const d = await api('init');
  S = d.settings; me = d.me; names = d.names; keys = d.keys; state = d.state;
  $('#login').hidden = $('#passkey').hidden = true; $('#app').hidden = false;
  document.querySelectorAll('.addname').forEach(e => e.hidden = !may('names')); $('#listen').hidden = !may('live'); $('#export').hidden = !may('export'); document.querySelectorAll('[data-need]').forEach(e => e.hidden = !may(e.dataset.need));
  if (!init.done) $('#offer').hidden = !me.code;
  fillChannels(); setLook({...d.look, style: me.style}); drawChannels(); drawSettings(d);
  if (!init.done && me.admin && !S.channels.length && !location.hash) location.hash = 'settings/channels';
  init.done = true;
}
