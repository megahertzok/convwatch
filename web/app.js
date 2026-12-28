'use strict';
const $ = s => document.querySelector(s);
const el = (tag, props = {}, ...kids) => { const e = Object.assign(document.createElement(tag), props); e.append(...kids); return e; };
const icon = n => { const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg'), u = document.createElementNS('http://www.w3.org/2000/svg', 'use'); s.setAttribute('class', 'i'); s.setAttribute('aria-hidden', 'true'); u.setAttribute('href', '#i-' + n); s.append(u); return s; };
const swap = (a, b) => el('span', {className: 'swap'}, icon(a), icon(b));
const hex = (n, w) => n.toString(16).toUpperCase().padStart(w, '0');
let S = {}, names = {radio: {}, tg: {}, status: {}}, keys = [], state = {}, oldest = null, playingId = null, page = 'calls';

async function api(path, body) {
  const r = await fetch('api/' + path, body ? {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)} : {});
  const d = await r.json().catch(() => ({error: 'The server sent an unreadable reply.'}));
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
const label = (type, id) => id ? names[type][id] || String(id) : 'Unknown';
const keyName = k => keys.find(x => x.kid === hex(k || 0, 4))?.label || 'Key ' + hex(k || 0, 4);
const alg = a => ({0x84: 'AES-256', 0x81: 'DES-OFB', 0x9F: 'DES-XL', 0x83: '3DES', 0x85: 'AES-128', 0xAA: 'ADP', 0x21: 'RC4', 0x22: 'DES', 0x24: 'AES-128', 0x25: 'AES-256'})[a] || (a ? 'ALG ' + hex(a, 2) : 'Privacy');

// ---- appearance
function setLook(l) {
  applyLook(l); try { localStorage.setItem('look', JSON.stringify(l)); } catch {}
  document.querySelectorAll('.site').forEach(e => e.textContent = l.department || 'ConvWatch');
  document.querySelectorAll('.logo').forEach(e => { e.hidden = !l.logo; if (l.logo) e.src = 'logo?' + l.logo; });
  $('#logo-remove').hidden = !l.logo;
  setTitle.site = l.department || 'ConvWatch'; setTitle();
}
function setTitle() { document.title = (state.alarm ? 'EMERGENCY | ' : '') + setTitle.site; }

// ---- names: every ID on screen is a button that opens this
function idButton(type, id, text) {
  if (!id && type !== 'status') return document.createTextNode(text || 'Unknown');
  const b = el('button', {className: 'id' + (names[type][id] ? '' : ' unnamed'), type: 'button', textContent: text || names[type][id] || String(id)});
  b.title = names[type][id] ? 'Change name' : 'Add a name';
  b.onclick = () => editName(type, id); return b;
}
function editName(type, id) {
  const d = $('#name-dialog'), f = d.querySelector('form');
  $('#name-title').textContent = ({radio: 'Radio ', tg: 'Talkgroup ', status: 'Status '})[type] + id;
  f.elements.name.value = names[type][id] || ''; f.querySelector('.err').textContent = '';
  $('#name-calls').hidden = type === 'status';
  $('#name-calls').onclick = guard(async () => { d.close(); await showCalls(type, id); });
  f.onsubmit = async e => {
    e.preventDefault();
    try {
      const name = f.elements.name.value.trim();
      await api('name', {type, id, name});
      if (name) names[type][id] = name; else delete names[type][id];
      d.close(); toast(name ? 'Name saved' : 'Name removed'); shown = Math.min(shown, 100); drawChannel(); await refresh();
    } catch (x) { f.querySelector('.err').textContent = x.message; }
  };
  d.showModal(); f.elements.name.select();
}
$('#name-cancel').onclick = () => $('#name-dialog').close();
async function showCalls(type, id) {
  await loadTalkgroupList();
  const f = $('#filters'); f.reset(); f.elements[type === 'tg' ? 'tg' : 'radio'].value = id; f.oninput();
  if (page === 'calls') scrollTo(0, 0); else location.hash = 'calls';
}

// ---- live channel
function describe(c) {
  const a = c.kind === 'analog';
  return {main: a ? ['Analog call'] : [idButton('radio', c.src), ' to ', idButton(c.kind === 'private' ? 'radio' : 'tg', c.tgt)],
    sub: [c.slot ? 'Slot ' + c.slot : '', c.emergency ? 'EMERGENCY' : '', a ? c.tone || 'No tone' : c.kind === 'private' ? 'Private call' : 'Group call',
      a ? '' : c.enc ? alg(c.alg) + ', ' + keyName(c.kid) + (c.have_key ? '' : ' (not loaded, audio muted)') : 'Clear', secs(c.ms)].filter(Boolean).join(', ')};
}
function drawChannel() {
  const cs = state.calls || [], box = $('#channel');
  box.className = 'channel';
  $('#chan-name').textContent = [S.name, S.frequency_mhz ? S.frequency_mhz.toFixed(4) + ' MHz' : ''].filter(Boolean).join(', ');
  let rows = [{main: 'Channel idle', sub: ''}];
  const bad = (main, sub) => { rows = [{main, sub}]; box.classList.add('bad'); };
  if (state.decoder === 'running' && cs.length) {
    rows = cs.map(describe);
    box.classList.add(cs.some(c => c.emergency) ? 'emerg' : cs.some(c => c.have_key) ? 'on' : 'nokey');
  } else if (state.decoder === 'setup') rows = [{main: 'Not set up yet', sub: state.message}];
  else if (state.decoder === 'starting') rows = [{main: 'Starting decoder', sub: ''}];
  else if (state.decoder === 'offline' && watchTask.busy) rows = [{main: 'Restarting ConvWatch', sub: 'Part of the system task you started. This page reconnects by itself.'}];
  else if (state.decoder === 'offline') bad('Lost contact with the server', 'Reconnecting.');
  else if (state.decoder !== 'running') bad('Decoder stopped', state.message);
  else if (S.source === 'mmdvm' && !state.modem) state.modem === false ? bad('Modem problem', state.modem_text) : rows = [{main: 'Starting modem', sub: ''}];
  $('#chan-calls').replaceChildren(...rows.map(x => el('div', {}, el('b', {}, ...[x.main].flat()), el('span', {textContent: x.sub}))));
  const al = state.alarm; $('#alarm').hidden = !al; setTitle();
  if (al) { $('#alarm-who').replaceChildren('Emergency from ', idButton('radio', al.src)); $('#alarm-text').textContent = [al.voice ? 'Voice call' : 'Alarm button, no voice', al.tgt ? label('tg', al.tgt) : '', when(al.at)].filter(Boolean).join(', '); }
  const on = state.decoder === 'running';
  $('#m-snr').textContent = on && state.snr != null ? state.snr.toFixed(1) + ' dB' : '–';
  $('#m-err').textContent = on && state.voice_errs != null ? state.voice_errs + ' /frame' : '–';
  $('#m-cfo').textContent = on && state.cfo != null ? state.cfo + ' Hz' : '–';
}
$('#alarm-clear').onclick = guard(() => api('alarm/clear', {}));
let es;
function connect() {
  es?.close(); es = new EventSource('api/live');
  es.onmessage = e => { const m = JSON.parse(e.data); if (m.t === 'state') { state = m.d; drawChannel(); } else later(); };
  es.onerror = () => { state = {...state, decoder: 'offline', calls: []}; drawChannel(); if (es.readyState === 2) setTimeout(() => api('init').then(connect).catch(() => { if (!$('#app').hidden) setTimeout(connect, 4000); }), 3000); };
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
  if (c.enc) tag(keyName(c.kid) + (c.has_audio ? '' : ', not decoded'), c.has_audio ? 't-ok' : 't-no');
  else if (!['data', 'control', 'analog', 'signal'].includes(c.kind)) tag('Clear', 't-dim');
  if (c.proto === 'DMR') tag('DMR slot ' + c.slot, 't-dim');
  const who = (type, id, extra) => { const n = names[type][id]; const td = el('td', {}, idButton(type, id)); const s = [n ? id : '', extra].filter(Boolean).join(', '); if (s) td.append(el('small', {textContent: s})); return td; };
  const act = el('td');
  if (c.has_audio) { const on = c.id === playingId && !$('#audio').paused, b = el('button', {className: 'play'}, swap('play', 'stop')); b.setAttribute('aria-label', 'Play recording'); b.setAttribute('aria-pressed', on); b.onclick = () => c.id === playingId && !$('#audio').paused ? $('#audio').pause() : play(c); act.append(b); }
  if (c.lat != null) { const b = el('button', {className: 'play pin'}, icon('pin')); b.setAttribute('aria-label', 'Show on map'); b.onclick = () => showOnMap(c); act.prepend(b); }
  if (c.enc) t.at(-1).title = alg(c.alg) + ', key ID ' + hex(c.kid || 0, 4);
  const type = el('td', {}, ...t);
  if (c.status != null) type.append(idButton('status', c.status, names.status[c.status] || 'Status ' + c.status));
  const note = c.status != null ? c.detail.replace(/^Status(, )?/, '') : sig && c.emergency ? 'Button press, no voice' : c.detail;
  if (note) type.append(sig && !c.emergency && c.status == null ? el('span', {textContent: note}) : el('small', {textContent: note}));
  const tr = el('tr', {className: c.id === playingId ? 'now' : ''}, el('td', {textContent: when(c.start)}), c.kind === 'analog' ? el('td', {textContent: 'No ID'}) : who('radio', c.src, c.talker),
    c.kind === 'analog' ? el('td', {textContent: c.tone || 'No tone'}) : who(c.to_radio ? 'radio' : 'tg', c.tgt, c.nac != null ? 'NAC ' + hex(c.nac, 3) : c.cc != null ? 'Color code ' + c.cc : ''), type,
    el('td', {textContent: sig ? c.times > 1 ? 'Sent ' + c.times + ' times' : '' : secs(c.ms ?? (c.kind === 'data' || c.kind === 'control' ? null : (c.end - c.start) * 1000))}), act);
  tr.dataset.id = c.id; return tr;
}
let shown = 0, group;
const groupOf = {
  talkgroup: c => c.to_radio ? 'Private calls and messages' : c.kind === 'analog' ? 'Analog' : c.tgt ? 'Talkgroup ' + (names.tg[c.tgt] ? `${names.tg[c.tgt]} (${c.tgt})` : c.tgt) : 'No talkgroup',
  radio: c => c.src ? label('radio', c.src) + (names.radio[c.src] ? ` (${c.src})` : '') : 'No radio ID'};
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
  const none = !body.children.length, f = query(); f.delete('sort');
  $('#calls-empty').hidden = !none;
  $('#calls-empty').textContent = [...f.values()].some(Boolean) ? 'No calls match these filters.' : 'No calls yet. They appear here as soon as someone keys up.';
}
async function loadTalkgroupList() {
  const s = $('#f-tg'), keep = s.value, rows = await api('talkgroups');
  s.replaceChildren(el('option', {value: '', textContent: 'All talkgroups'}), ...rows.sort((a, b) => a.id - b.id).map(t => el('option', {value: t.id, textContent: names.tg[t.id] ? `${names.tg[t.id]} (${t.id})` : t.id})));
  s.value = keep; if (s.selectedIndex < 0) s.value = '';
}
async function loadStats() {
  const s = await api('stats'), max = Math.max(1, ...s.hours.map(h => h[1]));
  const stat = (v, l) => el('div', {className: 'stat'}, el('b', {textContent: v}), el('span', {textContent: l}));
  const bars = el('div', {className: 'bars'}, ...s.hours.map(([h, n]) => { const i = el('i', {title: new Date(h * 1000).getHours() + ':00, ' + n + ' calls', className: n ? '' : 'z'}); i.style.height = n / max * 100 + '%'; return i; }));
  bars.setAttribute('role', 'img'); bars.setAttribute('aria-label', 'Calls per hour, last 24 hours. Busiest hour: ' + (max === 1 && !s.calls ? 0 : max));
  $('#stats').replaceChildren(stat(s.calls, 'calls today'), stat(air(s.ms), 'recorded today'), stat(s.radios, 'radios today'), ...(s.emergencies ? [stat(s.emergencies, 'emergency calls')] : []),
    el('div', {className: 'hours'}, bars, el('span', {textContent: 'Calls per hour, last 24 hours'})));
  $('#used').style.width = Math.min(100, s.used / 1e9 / S.max_gb * 100) + '%';
  $('#usage').textContent = `Using ${(s.used / 1e9).toFixed(2)} GB. ${(s.free / 1e9).toFixed(1)} GB free on the disk. The oldest recordings go first when the limit is reached.`;
}
function play(c) {
  playingId = c.id; $('#player').hidden = false;
  $('#playing').textContent = label('radio', c.src) + ', ' + when(c.start);
  const a = $('#audio'); a.src = 'api/audio/' + c.id; a.play().catch(() => {});
  mark();
}
function mark() { const on = !$('#audio').paused; document.querySelectorAll('#calls tr').forEach(r => { const me = +r.dataset.id === playingId; r.classList.toggle('now', me); r.querySelector('.play:not(.pin)')?.setAttribute('aria-pressed', me && on); }); }
for (const e of ['play', 'pause', 'ended']) $('#audio').addEventListener(e, mark);

const keyText = k => k ? k.split(',').map(Number).sort((a, b) => a - b).map(n => n < 0 ? 'Clear' : keyName(n)).join(', ') : '';

// ---- radios and talkgroups
async function loadNames(kind) {
  const type = kind === 'radios' ? 'radio' : 'tg', rows = await api(kind), body = $('#' + kind);
  if (body.contains(document.activeElement)) return;
  const cell = (l, v) => { const t = el('td', {textContent: v}); t.dataset.l = l; return t; };
  body.replaceChildren(...rows.map(r => {
    const i = el('input', {value: names[type][r.id] || '', maxLength: 60, placeholder: r.talker || 'Add a name'});
    i.setAttribute('aria-label', 'Name for ' + r.id);
    i.onkeydown = e => { if (e.key === 'Enter') i.blur(); };
    i.onchange = guard(async () => { await api('name', {type, id: r.id, name: i.value}); names[type][r.id] = i.value.trim(); drawChannel(); toast('Name saved'); });
    const b = el('button', {textContent: 'Show calls'}), show = el('td', {}, b); b.disabled = !r.calls;
    b.onclick = guard(() => showCalls(type, r.id));
    return el('tr', {}, el('td', {textContent: r.id}), el('td', {}, i), cell('Calls', r.calls), cell('Airtime', air(r.ms)), ...(type === 'tg' ? [cell('Radios', r.radios || 0), cell('Encryption', keyText(r.keys))] : []), cell('Last', r.last ? when(r.last) : 'Never'), ...(type === 'radio' ? [cell('First', r.first ? when(r.first) : '')] : []), show);
  }));
  $('#' + kind + '-empty').hidden = rows.length > 0;
}
async function refresh() {
  if (page === 'calls') await Promise.all([loadCalls(), loadStats(), loadTalkgroupList()]);
  else if (page === 'map') await loadMap();
  else if (page !== 'settings') await loadNames(page);
}

document.querySelectorAll('.addname').forEach(f => {
  const err = f.querySelector('.err'), type = f.dataset.type, kind = type === 'radio' ? 'radios' : 'talkgroups';
  const done = async t => { names = (await api('init')).names; await loadNames(kind); drawChannel(); toast(t); };
  f.onsubmit = async e => { e.preventDefault(); err.textContent = ''; try { await api('name', {type, id: f.elements.id.value, name: f.elements.name.value}); f.reset(); f.elements.id.focus(); await done('Name saved'); } catch (x) { err.textContent = x.message; } };
  const file = f.querySelector('[type=file]');
  file.onchange = async () => { err.textContent = ''; try { const r = await api('names/import', {type, csv: await file.files[0].text()}); await done(`${r.added} names imported` + (r.skipped ? `, ${r.skipped} lines skipped` : '')); } catch (x) { err.textContent = x.message; } file.value = ''; };
});

// ---- map
let map, dots, focus;
function showOnMap(c) { focus = c; const h = Math.ceil((Date.now() / 1000 - c.start) / 3600), s = $('#map-filters').hours; for (const o of s.options) if (+o.value >= h) { if (+s.value < h) s.value = o.value; break; } $('#map-filters').radio.value = ''; location.hash = 'map'; }
async function loadMap() {
  if (!map) {
    map = L.map('map', {zoomControl: true, attributionControl: true}).setView([39, -97], 4);
    L.tileLayer('https://tile.openstreetmap.org/{z}/{x}/{y}.png', {maxZoom: 19, attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a> contributors'}).addTo(map);
    dots = L.layerGroup().addTo(map);
  }
  map.invalidateSize();
  const rows = await api('locations?' + new URLSearchParams(new FormData($('#map-filters'))));
  if (map.getContainer().contains(document.activeElement) && loadMap.open && !focus) return;  // leave an open popup alone
  dots.clearLayers();
  const css = n => getComputedStyle(document.documentElement).getPropertyValue(n), latest = new Map();
  for (const c of rows) if (!latest.has(c.src)) latest.set(c.src, c);
  let target;
  for (const c of [...rows].reverse()) {
    const last = latest.get(c.src) === c, color = c.emergency ? css('--bad') : last ? css('--ok') : css('--blue');
    const m = L.circleMarker([c.lat, c.lon], {radius: last ? 9 : 5, color, weight: 2, fillColor: color, fillOpacity: last ? .85 : .35}).addTo(dots);
    if (last) m.bindTooltip(label('radio', c.src), {permanent: latest.size <= 25, direction: 'top', offset: [0, -8]});
    m.bindPopup(() => {
      const d = el('div', {className: 'pop'}, idButton('radio', c.src), el('span', {textContent: when(c.start) + (c.tgt ? ', to ' + label(c.to_radio ? 'radio' : 'tg', c.tgt) : '')}), el('span', {textContent: c.lat.toFixed(5) + ', ' + c.lon.toFixed(5)}));
      if (c.has_audio) { const b = el('button', {textContent: 'Play'}); b.prepend(icon('play')); b.onclick = () => play(c); d.append(b); }
      return d;
    });
    if (focus && focus.id === c.id) target = m;
  }
  map.off('popupopen popupclose').on('popupopen', () => loadMap.open = true).on('popupclose', () => loadMap.open = false);
  const f = new FormData($('#map-filters')), view = f.get('hours') + '|' + f.get('radio');
  if (target) { map.setView(target.getLatLng(), Math.max(map.getZoom(), 15)); target.openPopup(); }
  else if (rows.length && loadMap.view !== view) map.fitBounds(L.latLngBounds(rows.map(c => [c.lat, c.lon])).pad(.2), {maxZoom: 15});
  focus = null; loadMap.view = rows.length ? view : null;
  $('#map-note').textContent = rows.length ? `${rows.length} position${rows.length > 1 ? 's' : ''} from ${latest.size} radio${latest.size > 1 ? 's' : ''}` : 'No positions in this time range.';
}
$('#map-filters').oninput = () => later();
$('#map-filters').onsubmit = e => e.preventDefault();

// ---- live audio: 8 kHz mono PCM
let ctx, stopListen;
async function listen() {
  if (stopListen) return stopListen();
  const abort = new AbortController(), btn = $('#listen');
  ctx = new AudioContext(); let at = 0, tail = new Uint8Array(0);
  stopListen = () => { abort.abort(); ctx.close(); stopListen = null; btn.querySelector('.txt').textContent = 'Listen live'; btn.setAttribute('aria-pressed', 'false'); };
  btn.querySelector('.txt').textContent = 'Stop listening'; btn.setAttribute('aria-pressed', 'true');
  try {
    const r = (await fetch('api/listen', {signal: abort.signal})).body.getReader();
    for (;;) {
      const {done, value} = await r.read(); if (done) break;
      const b = new Uint8Array(tail.length + value.length); b.set(tail); b.set(value, tail.length);
      const n = b.length >> 1; tail = b.slice(n * 2); if (!n) continue;
      const v = new DataView(b.buffer), buf = ctx.createBuffer(1, n, 8000), out = buf.getChannelData(0);
      for (let i = 0; i < n; i++) out[i] = v.getInt16(i * 2, true) / 32768;
      if (at < ctx.currentTime || at > ctx.currentTime + 2) at = ctx.currentTime + 0.2;
      const s = ctx.createBufferSource(); s.buffer = buf; s.connect(ctx.destination); s.start(at); at += n / 8000;
    }
    throw new Error('ended');
  } catch (e) { if (stopListen && !abort.signal.aborted) { stopListen(); toast('Live audio stopped. Select Listen live to reconnect.'); } }
}

// ---- settings
function fill(form, s) {
  if ('nac' in s) s = {...s, nac_any: !s.nac};
  for (const i of form.elements) if (i.name in s && i.type !== 'radio') i.type === 'checkbox' ? i.checked = s[i.name] : i.value = s[i.name] ?? ''; }
function read(form) {
  const o = {}; for (const i of form.elements) if (i.name) o[i.name] = i.type === 'checkbox' ? i.checked : i.value;
  if (o.nac_any) o.nac = ''; else if ('nac_any' in o && !o.nac.trim()) throw new Error('Enter the NAC to listen for, or turn on Decode any NAC.');
  return o;
}
const TYPES = {aes256: ['AES-256', 64], des: ['DES-OFB / DES-XL', 16], adp: ['ADP / ARC4', 10]};
async function drawKeys() {
  $('#keywrap').hidden = !keys.length; $('#keys-empty').hidden = !!keys.length;
  const cell = (l, v) => { const t = el('td', {textContent: v}); t.dataset.l = l; return t; };
  $('#keys').replaceChildren(...keys.map(k => {
    const edit = el('button', {type: 'button', textContent: 'Edit'}), rm = el('button', {type: 'button', textContent: 'Remove'});
    edit.onclick = () => keyDialog(k);
    rm.onclick = guard(async () => { if (!confirm(`Remove ${k.label || 'key ' + k.kid}? Calls using it will be muted until you enter it again.`)) return; await api('keys/remove', {kid: k.kid}); await init(); toast('Key removed'); });
    return el('tr', {}, el('td', {textContent: k.label || 'No name'}), cell('Hex', k.kid), cell('Decimal', parseInt(k.kid, 16)), cell('Type', TYPES[k.type][0]), cell('Calls', k.calls), cell('Last', k.last ? when(k.last) : 'Never'), el('td', {}, edit, rm));
  }));
}
// The two ID boxes always show the same number, so a wrong guess about hex or decimal is visible at once.
function keyDialog(k = {}) {
  const d = $('#key-dialog'), f = d.querySelector('form'), e = f.elements, err = f.querySelector('.err'), editing = !!k.key || (k.kid && keys.some(x => x.kid === k.kid));
  f.reset(); err.textContent = ''; e.key.type = 'password';
  $('#key-title').textContent = editing ? 'Edit key' : 'Add key'; $('#key-another').hidden = editing;
  $('#key-label').textContent = editing ? 'New key (leave blank to keep the current one)' : 'Key';
  if (k.kid) { e.hex.value = k.kid; e.dec.value = parseInt(k.kid, 16); e.label.value = k.label || ''; }
  if (k.type) e.type.value = k.type;
  const help = () => {
    const h = e.hex.value.trim(), n = parseInt(h, 16), same = h && n < 10;
    $('#kid-help').textContent = !h ? 'Type the ID in either box and the other fills in. Letters A to F mean it is hex. Use the KID, not the CKR or slot number.'
      : same ? `ID ${n} is the same in hex and decimal.` : `Hex ${hex(n, 4)} is decimal ${n}. If your software shows ${/^[0-9]+$/.test(h) ? `"${h}" and calls it decimal, type it in the decimal box` : 'a different number, check which box you used'}.`;
  };
  e.hex.oninput = () => { const v = e.hex.value = e.hex.value.toUpperCase().replace(/^0X/, '').replace(/[^0-9A-F]/g, '').slice(0, 4); e.dec.value = v ? parseInt(v, 16) : ''; help(); };
  e.dec.oninput = () => { const v = e.dec.value = e.dec.value.replace(/\D/g, ''); const n = parseInt(v, 10); e.hex.value = v && n <= 65535 ? hex(n, 4) : ''; help(); if (n > 65535) $('#kid-help').textContent = 'The largest key ID is 65535.'; };
  const count = () => {
    const v = e.key.value.replace(/[\s:,-]/g, '').replace(/^0x/i, ''), bad = v.replace(/[0-9a-f]/gi, ''), fit = Object.entries(TYPES).find(t => t[1][1] === v.length);
    if (fit && !bad) e.type.value = fit[0];
    const need = TYPES[e.type.value][1];
    $('#key-help').textContent = !v ? (editing ? '' : `${need} hex digits. Spaces and dashes are fine.`) : bad ? `"${bad[0]}" is not a hex digit. Keys use only 0 to 9 and A to F.` : v.length === need ? `${need} digits, looks right for ${TYPES[e.type.value][0]}.` : `${v.length} of ${need} digits.`;
  };
  e.key.oninput = e.type.onchange = count; help(); count();
  f.onsubmit = async ev => {
    ev.preventDefault(); err.textContent = '';
    try {
      const r = await api('keys/add', {kid: e.hex.value, label: e.label.value, type: e.type.value, key: e.key.value, ...(editing ? {replace: k.kid} : {})});
      await init(); toast(`Key ${r.kid} saved`);
      if (ev.submitter?.value === 'another') { const t = e.type.value; keyDialog({type: t}); } else d.close();
    } catch (x) { err.textContent = x.message; }
  };
  if (!d.open) d.showModal();
  (k.kid ? e.label : e.label).focus();
}
$('#addkey').onclick = () => keyDialog();
$('#key-cancel').onclick = () => $('#key-dialog').close();
$('#key-dialog').addEventListener('close', () => $('#key-dialog form').reset());
async function drawMissing() {
  const calls = await api('calls?type=nokey'), seen = new Map();
  for (const c of calls) if (c.kid && !keys.some(k => parseInt(k.kid, 16) === c.kid)) seen.set(c.kid, c.alg);
  $('#missing').replaceChildren(...(seen.size ? [el('p', {textContent: 'Heard on the air without a key:'}), el('div', {className: 'row'}, ...[...seen].map(([kid, a]) => {
    const b = el('button', {type: 'button', textContent: `Add ${hex(kid, 4)} (${alg(a)})`}), t = {0x84: 'aes256', 0x25: 'aes256', 0x81: 'des', 0x9F: 'des', 0x22: 'des', 0xAA: 'adp', 0x21: 'adp'}[a];
    b.onclick = () => keyDialog({kid: hex(kid, 4), type: t}); return b;
  }))] : []));
}
const TASKS = {update: 'Updating ConvWatch', 'rtl-driver': 'Repairing the RTL-SDR driver', 'serial-setup': 'Setting up the GPIO serial port', reboot: 'Restarting the server', 'tunnel-on': 'Starting the Cloudflare tunnel', 'tunnel-off': 'Turning off the tunnel'};
function drawAdmin(a) {
  $('#ver').textContent = `Version ${a.version || 'unknown'}.` + (a.checked ? ` Last checked ${when(a.checked)}.` : '');
  const busy = a.requested || (a.state === 'running' && a.action), box = $('#task'), failed = a.state === 'failed';
  watchTask.busy = !!busy; box.hidden = !busy && !failed && !a.reboot;
  $('#task-title').textContent = busy ? TASKS[a.requested || a.action] || 'Working' : failed ? 'Last system task failed' : 'Restart needed';
  $('#task-text').textContent = busy ? 'You can leave this page. The work continues on the server.' : failed ? a.message : 'The server must restart to finish.';
  box.querySelector('button')?.remove();
  if (!busy && a.reboot) { const b = el('button', {className: 'primary', textContent: 'Restart the server'}); b.style.justifySelf = 'start'; b.onclick = guard(async () => { if (confirm('Restart the server now? Monitoring stops for a minute or two.')) await task('reboot'); }); $('#task-text').after(b); }
  $('#task-log').hidden = !a.log || (!busy && !failed); $('#task-log').textContent = a.log || ''; $('#task-log').scrollTop = 1e9;
  return busy;
}
async function task(action) { await api('admin', {action}); drawAdmin({...await api('admin'), requested: action}); watchTask(); }
function watchTask() {
  clearTimeout(watchTask.t);
  watchTask.t = setTimeout(async () => { try { const a = await api('admin'); if (watchTask.v && a.version !== watchTask.v) return location.reload(); if (!drawAdmin(a)) { toast(a.state === 'failed' ? 'That did not work. Details are under Settings.' : 'Done'); await init(); return hardware(); } } catch {} watchTask(); }, 2500);
}

// ---- hardware detection
let modems = [];
async function hardware() {
  const h = await api('hardware'), box = $('#found'), rows = [];
  const add = (name, text, problem, btn, fn) => { const b = btn && el('button', {type: 'button', textContent: btn}); if (b) b.onclick = guard(fn); rows.push(el('div', {className: problem ? 'problem' : ''}, icon(name === 'x' ? 'usb' : name), el('div', {}, el('span', {textContent: text[0]}), el('small', {textContent: text[1]})), ...(b ? [b] : []))); };
  const f = $('#f-radio');
  const use = (o, note) => { fill(f, o); showSource(); toast(note); };
  const same = {}; for (const d of h.rtl) same[d.serial] = (same[d.serial] || 0) + 1;
  for (const d of h.rtl) {
    const id = d.serial && same[d.serial] === 1 && /^[A-Za-z0-9_-]{1,32}$/.test(d.serial) ? (/^[0-9]{1,7}$/.test(d.serial) ? String(d.index) : d.serial) : String(d.index);
    if (d.problem) add('usb', [d.name, d.problem], true, 'Fix driver', () => task('rtl-driver'));
    else add('usb', [d.name, `RTL-SDR number ${d.index}` + (d.serial ? `, serial ${d.serial}` : '')], false, 'Use this', () => use({source: 'rtl', device: id}, 'Selected. Check the frequency, then save.'));
  }
  if (!h.rtl.length) add('usb', ['No RTL-SDR dongle found', 'Plug it in, then scan again.'], S.source === 'rtl');
  else if (!h.driver) add('usb', ['RTL-SDR driver not installed', 'ConvWatch needs its own copy for current dongles.'], true, 'Install driver', () => task('rtl-driver'));
  for (const m of modems) m.error ? add('chip', [m.port, m.error], true) : add('chip', [m.name, `${m.port} at ${m.baud}` + (m.in_use ? ', in use now' : '')], false, m.in_use ? '' : 'Use this', () => use({source: 'mmdvm', modem_port: m.port, modem_baud: m.baud}, 'Selected. Check the frequency, then save.'));
  if (h.header.pi && !h.header.ready) add('chip', ['GPIO serial port is off', 'Only needed for an MMDVM hat. Turning it on disables Bluetooth on the Pi.'], false, 'Turn on', async () => { if (confirm('Turn on the GPIO serial port for an MMDVM hat? This disables Bluetooth and needs a restart.')) await task('serial-setup'); });
  if (h.rtl.some(d => !d.problem) && h.driver) { const b = el('button', {type: 'button', textContent: 'Reinstall driver'}); b.onclick = guard(() => task('rtl-driver')); rows.push(el('div', {}, icon('usb'), el('div', {}, el('span', {textContent: 'RTL-SDR driver installed'}), el('small', {textContent: 'Version ' + h.driver})), b)); }
  box.replaceChildren(...rows);
  $('#ports').replaceChildren(...h.ports.map(p => el('option', {value: p})));
}
function showSource() {
  const f = $('#f-radio');
  if (f.source.value === 'mmdvm') f.mode.value = 'p25';
  f.mode.disabled = f.source.value === 'mmdvm';
  document.querySelectorAll('[data-source]').forEach(d => d.hidden = d.dataset.source !== f.source.value);
  document.querySelectorAll('[data-mode]').forEach(d => d.hidden = !d.dataset.mode.split(' ').includes(f.mode.value));
  $('#nac-one').hidden = f.nac_any.checked;
}
$('#f-radio').source.onchange = $('#f-radio').mode.onchange = $('#f-radio').nac_any.onchange = showSource;
$('#scan').onclick = guard(async () => { const b = $('#scan'); b.disabled = true; b.textContent = 'Scanning'; try { modems = await api('probe', {}); await hardware(); toast(modems.some(m => m.name) ? 'Found an MMDVM board' : 'Scan finished. No MMDVM board answered.'); } finally { b.disabled = false; b.textContent = 'Scan for hardware'; } });

function onForm(id, fn) {
  const f = $(id), err = f.querySelector('.err');
  f.onsubmit = async e => { e.preventDefault(); err.textContent = ''; const b = e.submitter; if (b) b.disabled = true; try { await fn(f); } catch (x) { err.textContent = x.message; } finally { if (b) b.disabled = false; } };
}
function drawPublic(d) {
  const t = d.admin.tunnel;
  $('#f-public').public_host.value = S.public_host;
  $('#pub-state').textContent = t === 'on' ? `Tunnel is on for https://${S.public_host}. Signing in there needs a passkey.` : t === 'down' ? 'The tunnel is set up but not running. Run "sudo convwatch status" on the server.' : 'Off. This is optional. ConvWatch works fully on your own network without it.';
  $('#tunnel-off').hidden = !t || t === 'off'; $('#addpass').hidden = !S.public_host;
  $('#passkeys').replaceChildren(...d.passkeys.map(p => { const b = el('button', {type: 'button', textContent: 'Remove'}); b.onclick = guard(async () => { if (!confirm(`Remove "${p.name}"? That device is signed out at once.`)) return; await api('passkeys/remove', {id: p.id}); await init(); }); return el('li', {}, el('span', {textContent: `${p.name}, ` + (p.used ? 'last used ' + when(p.used) : 'not used yet')}), b); }));
}
$('#addpass').onclick = guard(async () => { $('#enroll-link').value = (await api('passkeys/link', {})).link; $('#enroll').hidden = false; $('#enroll-link').select(); });
$('#copylink').onclick = guard(async () => { await navigator.clipboard.writeText($('#enroll-link').value); toast('Link copied'); });
$('#tunnel-off').onclick = guard(async () => { if (!confirm('Turn off remote access?')) return; await api('tunnel', {on: false}); watchTask(); toast('Turning off'); });
const saveSettings = async (f, msg) => { S = await api('settings', read(f)); fill(f, S); showSource(); drawChannel(); toast(msg); };
onForm('#f-radio', f => saveSettings(f, 'Saved'));
onForm('#f-store', f => saveSettings(f, 'Limits saved'));
onForm('#f-look', async f => { S = await api('settings', {department: f.department.value, accent: f.accent.value, theme: f.theme.value}); setLook({...applyLook.last, department: S.department, accent: S.accent, theme: S.theme}); toast('Appearance saved'); });
$('#f-look').oninput = e => { const f = e.currentTarget; if (e.target.type !== 'file') applyLook({...applyLook.last, accent: f.accent.value, theme: f.theme.value}); };
$('#logo-file').onchange = async e => {
  const file = e.target.files[0], err = $('#f-look .err'); err.textContent = ''; if (!file) return;
  try { const image = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = no; r.readAsDataURL(file); }); setLook((await api('logo', {image})).look); toast('Logo saved'); } catch (x) { err.textContent = x.message || 'That file could not be read.'; } e.target.value = '';
};
$('#logo-remove').onclick = guard(async () => { setLook((await api('logo', {})).look); toast('Logo removed'); });
onForm('#f-pass', async f => { await api('password', read(f)); f.reset(); toast('Password changed'); });
onForm('#f-public', async f => { await api('tunnel', {on: true, ...read(f)}); f.token.value = ''; await init(); watchTask(); });
onForm('#f-update', () => task('update'));
$('#f-update').auto_update.onchange = guard(async e => { S = await api('settings', {auto_update: e.target.checked}); toast(S.auto_update ? 'Nightly updates on' : 'Nightly updates off'); });
$('#showkey').onchange = e => $('#key-dialog form').elements.key.type = e.target.checked ? 'text' : 'password';
for (const b of document.querySelectorAll('.signout')) b.onclick = guard(async () => { await api('logout', {}); location.reload(); });
$('#restart').onclick = guard(async () => { await api('restart', {}); toast('Decoder restarting'); });
$('#showlog').onclick = guard(async () => { const p = $('#log'); p.textContent = (await api('log')).lines.join('\n') || 'The log is empty.'; p.hidden = false; p.scrollTop = p.scrollHeight; });
$('#filters').oninput = () => { shown = 0; $('#export').href = 'api/calls.csv?' + query(); later(); };
$('#filters').onsubmit = e => e.preventDefault();
$('#more').onclick = guard(() => loadCalls(true));
$('#listen').onclick = guard(async () => listen());
$('#closeplayer').onclick = () => { $('#audio').pause(); $('#player').hidden = true; playingId = null; mark(); };

// ---- shell
function route() {
  page = ['radios', 'talkgroups', 'map', 'settings'].includes(location.hash.slice(1)) ? location.hash.slice(1) : 'calls';
  for (const p of ['calls', 'radios', 'talkgroups', 'map', 'settings']) $('#p-' + p).hidden = p !== page;
  document.querySelectorAll('nav a').forEach(a => a.hash === '#' + page ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current'));
  if (page === 'settings') { loadStats().catch(() => {}); guard(hardware)(); guard(drawMissing)(); } else guard(refresh)();
}
window.onhashchange = () => { route(); scrollTo(0, 0); };
const b64 = b => btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=/g, '');
const unb64 = s => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0));
let enroll = (location.hash.match(/^#enroll=([\w-]+)$/) || [])[1];
if (enroll) history.replaceState(null, '', '/');
async function showLogin() {
  es?.close(); $('#app').hidden = true;
  const {public: pub, look} = await (await fetch('api/signin')).json(); setLook(look);
  $(pub ? '#passkey' : '#login').hidden = false;
  if (!pub) return $('#login').password.focus();
  $('#pk-label').hidden = !enroll; $('#pk-go span').textContent = enroll ? 'Create passkey' : 'Sign in with a passkey';
}
$('#pk-go').onclick = async () => {
  const err = $('#passkey .err'); err.textContent = '';
  try {
    if (!window.PublicKeyCredential) throw new Error('This browser does not support passkeys.');
    const o = await api('passkey/options', enroll ? {token: enroll} : {}), challenge = unb64(o.challenge);
    if (enroll) {
      const c = await navigator.credentials.create({publicKey: {challenge, rp: {id: o.rp, name: 'ConvWatch'}, user: {id: crypto.getRandomValues(new Uint8Array(16)), name: 'convwatch', displayName: 'ConvWatch'},
        pubKeyCredParams: [-7, -8, -257].map(alg => ({type: 'public-key', alg})), authenticatorSelection: {residentKey: 'required', userVerification: 'required'}, attestation: 'none'}});
      await api('passkey/register', {token: enroll, name: $('#pk-name').value, client: b64(c.response.clientDataJSON), attestation: b64(c.response.attestationObject)});
      enroll = null; await showLogin(); toast('Passkey created. Now sign in with it.');
    } else {
      const c = await navigator.credentials.get({publicKey: {challenge, rpId: o.rp, userVerification: 'required'}});
      await api('passkey/login', {id: c.id, client: b64(c.response.clientDataJSON), auth: b64(c.response.authenticatorData), signature: b64(c.response.signature)});
      await init(); connect(); route();
    }
  } catch (e) { err.textContent = e.name === 'NotAllowedError' ? 'The passkey request was cancelled or timed out.' : e.message; }
};
async function init() {
  const d = await api('init');
  S = d.settings; names = d.names; keys = d.keys; state = d.state;
  $('#login').hidden = $('#passkey').hidden = true; $('#app').hidden = false;
  document.querySelectorAll('[data-local]').forEach(e => e.hidden = d.public); drawPublic(d);
  if (!init.done) { fill($('#f-radio'), S); fill($('#f-store'), S); fill($('#f-update'), S); fill($('#f-look'), S); $('#f-look').accent.value = S.accent; if (!S.frequency_mhz && !location.hash) location.hash = 'settings'; init.done = true; }
  setLook(d.look); drawChannel(); drawKeys(); showSource(); watchTask.v ??= d.admin.version; if (drawAdmin(d.admin)) watchTask();
}
onForm('#login', async f => { await api('login', {password: f.password.value}); f.reset(); await init(); connect(); route(); });
init().then(() => { connect(); route(); }).catch(e => { if ($('#login').hidden && $('#passkey').hidden) { document.body.prepend(el('p', {className: 'empty', textContent: 'Cannot reach ConvWatch: ' + e.message})); } });
