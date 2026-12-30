'use strict';
// ---- settings: one category at a time
let last = {};  // the newest /api/init reply
const cats = [...document.querySelectorAll('.panes>[data-cat]')];
const mayOpen = s => 'admin' in s.dataset ? me.admin : !s.dataset.perm || may(s.dataset.perm);
function openSettings(want) {
  const open = cats.filter(mayOpen), cur = open.find(s => s.dataset.cat === want) || open[0];
  let group; $('.cats').replaceChildren(...open.flatMap(s => { const a = el('a', {href: '#settings/' + s.dataset.cat, className: s.dataset.cat === 'keys' && setTitle.due ? 'due' : ''}, icon(s.dataset.icon), s.dataset.title); if (s === cur) a.setAttribute('aria-current', 'page'); const head = s.dataset.group && s.dataset.group !== group ? [el('h3', {textContent: group = s.dataset.group})] : []; return [...head, a]; }));
  for (const s of cats) s.hidden = s !== cur;
  document.querySelectorAll('[data-admin]').forEach(e => { if (!e.dataset.cat) e.hidden = !me.admin; });
  const tab = $('.cats [aria-current]'); $('.cats').scrollLeft = tab.offsetLeft - 20;
  guard(refreshSettings)();
}
const showing = () => cats.find(s => !s.hidden)?.dataset.cat;
async function refreshSettings() {
  const c = showing();
  if (c === 'system') await Promise.all([loadStats(), loadHealth()]); else if (c === 'receivers') await hardware(); else if (c === 'keys') await drawMissing(); else if (c === 'logs') await loadSignals(); else if (c === 'updates') { drawBackup(); await Promise.all([drawNotes(), drawRuns()]); } else if (c === 'tones') await drawTones(); else if (c === 'audit') await loadAudit(); else if (c === 'watch') await drawWatch(); else if (c === 'noise') await drawNoise(); else if (c === 'transcripts') { await drawTexts(); await loadQueue(); }
}
function fill(form, s) { for (const i of form.elements) if (i.name in s && i.type !== 'radio') i.type === 'checkbox' ? i.checked = s[i.name] : i.value = s[i.name] ?? ''; }
function read(form) { const o = {}; for (const i of form.elements) if (i.name) o[i.name] = i.type === 'checkbox' ? i.checked : i.value; return o; }
// A switch with details: they show only while it is on. Switching off counts at once and keeps everything that was set.
function onSwitch(form, isOn, off) {
  const box = form.elements.on, draw = () => { for (const w of form.querySelectorAll('[data-when=on]')) w.hidden = !box.checked; };
  box.onchange = async () => { draw(); form.querySelector('.err').textContent = ''; if (box.checked || !isOn()) return; try { if (await off() === false) { box.checked = true; draw(); } } catch (x) { box.checked = true; draw(); form.querySelector('.err').textContent = x.message; } };
  draw(); return draw;
}
function onForm(id, fn) {
  const f = typeof id === 'string' ? $(id) : id, err = f.querySelector('.err');
  f.onsubmit = async e => { e.preventDefault(); err.textContent = ''; const b = e.submitter; if (b) b.disabled = true; try { await fn(f); } catch (x) { err.textContent = x.message; } finally { if (b) b.disabled = false; } };
}
function openDialog(id, title, save, remove) {  // the shape every editor shares
  const d = $(id), f = d.querySelector('form'), rm = f.querySelector('.remove'); f.reset(); f.querySelector('.err').textContent = ''; f.querySelector('h2').textContent = title;
  f.querySelector('.cancel').onclick = () => d.close();
  if (rm) { rm.hidden = !remove; rm.onclick = async () => { try { if (await remove() === false) return; d.close(); await init(); } catch (x) { f.querySelector('.err').textContent = x.message; } }; }
  onForm(f, async () => { if (await save(f) === false) return; d.close(); await init(); });
  d.showModal(); return f;
}
const item = (title, sub, look, ...buttons) => el('div', {className: 'item ' + look}, el('div', {}, el('b', {textContent: title}), ...[sub].flat().filter(Boolean).map(t => el('small', {textContent: t}))), el('div', {className: 'row'}, ...buttons));
const button = (text, fn) => { const b = el('button', {type: 'button', textContent: text}); b.onclick = guard(async () => fn()); return b; };

// ---- channels
const MODES = {p25: 'P25', dmr: 'DMR', both: 'P25 and DMR', p25a: 'P25 and analog', dmra: 'DMR and analog', analog: 'Analog FM', am: 'AM, aircraft'}, HEARS = {both: ['p25', 'dmr'], p25a: ['p25', 'analog'], dmra: ['dmr', 'analog']}, hears = (c, kind) => (HEARS[c.mode] || [c.mode]).includes(kind);
const recvName = r => r.source === 'mmdvm' ? 'MMDVM on ' + r.modem_port : 'RTL-SDR ' + (r.device.length > 2 ? 'serial ' : 'number ') + r.device;
function settingsState() { if (me.admin && showing() === 'channels') drawChannelList(); }
function drawChannelList() {
  $('#chanlist').replaceChildren(...S.channels.map(c => {
    const {rows} = c.enabled ? channelState(c) : {rows: [{main: 'Turned off', sub: ''}]}, r = S.receivers.find(x => x.id === c.receiver);
    const now = rows.map(x => [x.main].flat().map(p => p.textContent ?? p).join('')).join(' / ') + (rows[0].sub ? ', ' + rows[0].sub : '');
    return item(c.name, [`${c.frequency_mhz.toFixed(4)} MHz, ${MODES[c.mode]}` + (c.priority ? ', priority' : '') + (S.receivers.length > 1 && r ? ', ' + recvName(r) : ''), now], c.enabled && !isPaused(c) ? '' : 'off', ...(c.enabled ? [isPaused(c) ? button('Resume', () => resume(c)) : button('Pause', () => pauseChannel(c))] : []), button('Edit', () => editChannel(c)));
  }));
  if (!S.channels.length) $('#chanlist').append(el('p', {className: 'hint', textContent: 'Add the output frequency of the repeater you want to hear.'}));
}
// Says plainly what a set of channels costs. Used for the saved set and for one being edited.
function planText(plan, name, draft) {
  return plan.filter(p => p.stops.length && p.stops.flat().length > 1).map(p => {
    const r = S.receivers.find(x => x.id === p.receiver), who = S.receivers.length > 1 && r ? recvName(r) : 'This receiver', all = p.stops.flat().length;
    if (!p.hops) return el('div', {className: 'plan ok'}, el('b', {textContent: `${who} hears all ${all} channels at once, nothing missed`}), el('p', {textContent: `They fit inside ${p.span_mhz.toFixed(2)} MHz, so the receiver never has to retune. Calls at the same time are all recorded.`}));
    const lap = state.tuners[p.receiver]?.lap_ms, ms = !draft && lap || p.lap_ms;
    const box = el('div', {className: 'plan warn'}, el('b', {textContent: `${who} has to scan`}),
      el('p', {textContent: `The channels span ${p.span_mhz.toFixed(1)} MHz and one RTL-SDR hears about 1.9 MHz at a time. It will hop between these groups:`}),
      el('ol', {}, ...p.stops.map(s => el('li', {textContent: s.map(name).join(', ') + (s.length > 1 ? ' (heard together)' : '')}))),
      el('ul', {}, ...[`While it follows a call in one group, calls in the other groups are missed completely.`,
        `A full round takes ${!draft && lap ? '' : 'about '}${(ms / 1000).toFixed(2)} s with no calls${!draft && lap ? ', measured' : ''}, so the first fraction of a second of a call can be cut.`,
        `An encrypted call can lose up to half a second more, because its key information is sent at the start and then only every 0.36 s.`,
        `Short bursts such as an emergency alarm, status or MDC ID can slip by between visits. Do not count on scanning for those.`].map(t => el('li', {textContent: t}))),
      el('p', {}, el('strong', {textContent: 'Recommended: '}), 'a second RTL-SDR (often under $40) for the far group, or fewer groups. Mark the channel that matters most as priority and it is visited between all the others.'));
    return box;
  });
}
function pauseChannel(c) { openDialog('#pause-dialog', 'Pause ' + c.name, async f => { await api('channels/pause', {id: c.id, minutes: +f.elements.minutes.value}); toast(c.name + ' is paused'); }); }
function editChannel(c) {
  const fresh = !c, d = $('#chan-dialog'); let plan = null;
  const f = openDialog('#chan-dialog', fresh ? 'Add channel' : 'Edit channel', async f => {
    const box = f.querySelector('.planpreview [type=checkbox]');
    await preview(); if (plan?.ask && !(f.querySelector('.planpreview [type=checkbox]')?.checked || box?.checked)) throw new Error('Read the scanning drawbacks above and tick the box to accept them.');
    await api('channels', {channel: value(), accept: !!plan?.ask}); toast('Channel saved');
  }, fresh ? null : async () => { if (!confirm(`Remove ${c.name}? Its recorded calls stay in the log.`)) return false; await api('channels/remove', {id: c.id}); });
  f.elements.receiver.replaceChildren(...S.receivers.map(r => el('option', {value: r.id, textContent: recvName(r)}))); f.elements.receiver.parentElement.hidden = S.receivers.length < 2;
  const v = c || {name: '', frequency_mhz: '', enabled: true, priority: false, mode: 'p25', nac: '', color_code: '', slot: 'both', bp_key: '', tone: '', squelch: 'auto', squelch_margin: 0, squelch_level: -60, analog_width: 'wide', modulation: 'c4fm', receiver: S.receivers[0].id};
  const dpl = v.tone.match(/^D(\d{3})([NI])$/), pick = (sel, list, text) => f.elements[sel].replaceChildren(...list.map(t => el('option', {value: t, textContent: text(t)})));
  pick('tone_pl', last.tones.pl, t => t + ' Hz'); pick('tone_dpl', last.tones.dpl, t => t);
  fill(f, {...v, nac_any: !v.nac, tone_kind: dpl ? 'dpl' : v.tone ? 'pl' : '', tone_pl: v.tone && !dpl ? v.tone : '100.0', tone_dpl: dpl ? dpl[1] : '023', tone_inv: dpl?.[2] === 'I'});
  const value = () => { const o = read(f); if (o.nac_any) o.nac = ''; else if (hears(o, 'p25') && !o.nac.trim()) throw new Error('Enter the NAC to listen for, or turn on Decode any NAC.'); return {...o, tone: o.tone_kind === 'dpl' ? `D${o.tone_dpl}${o.tone_inv ? 'I' : 'N'}` : o.tone_kind === 'pl' ? o.tone_pl : '', receiver: +o.receiver, paused: c?.paused || 0, id: c?.id || 0}; };
  const shape = () => { f.querySelectorAll('[data-mode]').forEach(e => e.hidden = !e.dataset.mode.split(' ').includes(f.elements.mode.value)); const am = f.elements.mode.value === 'am', q = f.elements.squelch;
    f.querySelector('.freqname').textContent = am ? 'Frequency (MHz)' : 'Repeater output (MHz)'; f.elements.frequency_mhz.placeholder = am ? '121.5' : '453.1250';
    [...f.elements.analog_width.options].forEach((o, i) => o.textContent = (am ? ['Normal, 25 kHz spacing', 'Narrow, 8.33 kHz spacing'] : ['Wide, 25 kHz', 'Narrow, 12.5 kHz'])[i]);
    q.options[1].hidden = q.options[1].disabled = am; if (am && q.value === 'noise') q.value = 'auto';
    f.querySelectorAll('[data-squelch]').forEach(e => e.hidden = (e.dataset.squelch === 'level') !== (q.value === 'level')); $('#nac-one').hidden = f.elements.nac_any.checked; f.querySelectorAll('[data-tone]').forEach(e => e.hidden = !e.dataset.tone.split(' ').includes(f.elements.tone_kind.value)); };
  async function preview() {
    const box = f.querySelector('.planpreview'), kept = box.querySelector('[type=checkbox]')?.checked;
    if (!(parseFloat(f.elements.frequency_mhz.value) >= 24)) { plan = null; return box.replaceChildren(); }
    try { plan = await api('plan', {channel: value()}); } catch (e) { plan = null; return box.replaceChildren(); }
    if (!d.open) return;
    const mine = plan.plan.filter(p => p.receiver === +f.elements.receiver.value); box.replaceChildren(...planText(mine, id => plan.names[id], true));
    if (plan.ask) box.append(el('label', {className: 'check'}, el('input', {type: 'checkbox', checked: !!kept}), ' I understand that some transmissions could be missed'));
  }
  f.oninput = e => { shape(); if (e.target.closest('.planpreview')) return; clearTimeout(f.t); f.t = setTimeout(preview, 350); };
  shape(); if (!fresh) preview(); f.elements.name.focus();
}
$('#addchan').onclick = () => editChannel();

// ---- receivers
function editReceiver(r, preset) {
  const f = openDialog('#recv-dialog', r ? 'Edit receiver' : 'Add receiver', async f => {
    const o = {...read(f), id: r?.id || 0};
    const p = await api('plan', {receiver: o}); if (p.ask && !confirm('With this change a receiver has to scan and some transmissions could be missed. Save it?')) return false;
    await api('receivers', {receiver: o, accept: p.ask}); toast('Receiver saved');
  }, r && S.receivers.length > 1 ? async () => { if (!confirm('Remove this receiver?')) return false; await api('receivers/remove', {id: r.id}); } : null);
  fill(f, {source: 'rtl', device: String(S.receivers.length), gain: 0, ppm: 0, auto_ppm: false, bias_tee: false, modem_port: '', modem_baud: 115200, modem_offset: 0, modem_level: 50, modem_invert: false, ...r, ...preset});
  const shape = () => f.querySelectorAll('[data-source]').forEach(e => e.hidden = e.dataset.source !== f.elements.source.value); f.oninput = shape; shape();
}
$('#addrecv').onclick = () => editReceiver();
function drawReceivers() {
  $('#recvlist').replaceChildren(...S.receivers.map(r => { const on = S.channels.filter(c => c.receiver === r.id && c.enabled).map(c => c.name), t = state.tuners[r.id];
    return item(recvName(r), [on.length ? 'Hears ' + on.join(', ') : 'No channels yet', t?.dropped > 50 ? 'This computer is not keeping up: some samples were dropped. Monitor fewer channels.' : ''], '', button('Edit', () => editReceiver(r))); }));
}
let modems = [];
async function hardware() {
  const h = await api('hardware'), rows = [];
  const add = (name, text, problem, btn, fn) => rows.push(el('div', {className: problem ? 'problem' : ''}, icon(name), el('div', {}, el('span', {textContent: text[0]}), el('small', {textContent: text[1]})), ...(btn ? [button(btn, fn)] : [])));
  const same = {}; for (const d of h.rtl) same[d.serial] = (same[d.serial] || 0) + 1;
  // Which physical dongle each saved receiver opens. With twin serials the driver opens the first one it finds.
  const opens = dev => (h.rtl.find(d => d.serial === dev) || h.rtl.find(d => String(d.index) === dev))?.index, used = S.receivers.filter(r => r.source === 'rtl').map(r => opens(r.device)), spare = S.receivers.find(r => !S.channels.some(c => c.receiver === r.id));
  for (const d of h.rtl) {
    const id = d.serial && same[d.serial] === 1 && /^[A-Za-z0-9_-]{1,32}$/.test(d.serial) ? (/^[0-9]{1,7}$/.test(d.serial) ? String(d.index) : d.serial) : String(d.index);
    const mine = used.includes(d.index), text = `RTL-SDR number ${d.index}` + (d.serial ? `, serial ${d.serial}` : '');
    if (d.problem) add('usb', [d.name, d.problem], true, 'Fix driver', () => task('rtl-driver'));
    else add('usb', [d.name, text + (mine ? ', in use' : '')], false, mine ? '' : 'Use this', () => editReceiver(spare, {source: 'rtl', device: id}));
  }
  if (!h.rtl.length) add('usb', ['No RTL-SDR dongle found', 'Plug it in, then scan again.'], S.receivers.some(r => r.source === 'rtl'));
  else if (!h.driver) add('usb', ['RTL-SDR driver not installed', 'ConvWatch needs its own copy for current dongles.'], true, 'Install driver', () => task('rtl-driver'));
  if (h.rtl.length > 1 && Object.values(same).some(n => n > 1)) add('usb', ['Two dongles share a serial number', 'They can swap places after a restart. Give each one its own.'], true, 'Label them', labelDongles);
  for (const m of modems) m.error ? add('chip', [m.port, m.error], true) : add('chip', [m.name, `${m.port} at ${m.baud}` + (m.in_use ? ', in use now' : '')], false, m.in_use ? '' : 'Use this', () => editReceiver(spare, {source: 'mmdvm', modem_port: m.port, modem_baud: m.baud}));
  if (h.header.pi && !h.header.ready) add('chip', ['GPIO serial port is off', 'Only needed for an MMDVM hat. Turning it on disables Bluetooth on the Pi.'], false, 'Turn on', async () => { if (confirm('Turn on the GPIO serial port for an MMDVM hat? This disables Bluetooth and needs a restart.')) await task('serial-setup'); });
  if (h.rtl.some(d => !d.problem) && h.driver) add('usb', ['RTL-SDR driver installed', 'Version ' + h.driver], false, 'Reinstall driver', () => task('rtl-driver'));
  $('#found').replaceChildren(...rows); $('#ports').replaceChildren(...h.ports.map(p => el('option', {value: p})));
}
$('#scan').onclick = guard(async () => { const b = $('#scan'); b.disabled = true; b.textContent = 'Scanning'; try { modems = await api('probe', {}); await hardware(); toast(modems.some(m => m.name) ? 'Found an MMDVM board' : 'Scan finished. No MMDVM board answered.'); } finally { b.disabled = false; b.textContent = 'Scan for hardware'; } });

// ---- labeling dongles, one at a time
async function labelDongles() {
  const d = $('#label-dialog'), f = d.querySelector('form'), next = f.querySelector('.primary'), other = f.querySelector('.other'), stop = f.querySelector('.cancel'), body = f.querySelector('.body'), err = f.querySelector('.err');
  const done = [], para = (...t) => el('p', {}, ...t), strong = t => el('strong', {textContent: t}), waiting = t => el('p', {className: 'waiting', textContent: t});
  let seen = [], tick = null, live = true, complete = false, timer, acts = {};
  const taken = () => new Set(done.map(x => x.serial)), suggest = () => { for (let n = 1; ; n++) { const s = 'CW' + String(n).padStart(2, '0'); if (!taken().has(s)) return s; } };
  // One screen. watch(list) runs each second with the dongles plugged in, and may move on by itself.
  function screen(step, title, content, {go, label = 'Next', alt, altLabel, watch, ready = true} = {}) {
    err.textContent = ''; f.querySelector('h2').textContent = title; body.replaceChildren(...content);
    f.querySelector('.trail').replaceChildren(...['Get ready', 'Label each one', 'Assign them'].map((t, i) => el('li', {className: i < step ? 'done' : i === step ? 'now' : '', textContent: t})));
    next.hidden = !go; next.textContent = label; next.disabled = !ready; other.hidden = !alt; other.textContent = altLabel || ''; acts = {go, alt}; tick = watch;
  }
  const run = async fn => { err.textContent = ''; next.disabled = other.disabled = true; try { await fn(); } catch (e) { err.textContent = e.message; next.disabled = false; } other.disabled = false; };
  f.onsubmit = e => { e.preventDefault(); if (acts.go && !next.disabled) run(acts.go); }; other.onclick = () => run(acts.alt); stop.onclick = () => d.close();
  async function look() { if (!live) return; try { seen = (await api('dongles', {on: true})).rtl; if (live) tick?.(seen); } catch (e) { if (live) err.textContent = e.message; } if (live) timer = setTimeout(look, 1000); }
  d.addEventListener('close', async () => { live = false; clearTimeout(timer); try { await api('dongles', {on: false}); await init(); await refreshSettings(); if (!complete && done.some(x => x.wrote)) alert('You stopped before the last step. Some dongles have a new serial number, but the receivers still look for the old ones. Run the guide again to finish. Dongles you already labeled keep their numbers.'); } catch (e) { toast(e.message); } }, {once: true});

  const intro = () => screen(0, 'Label your dongles', [para('Each dongle gets its own serial number, and you write the same thing on the outside. After that ConvWatch always knows which is which, whatever port they are in.'),
    el('ul', {className: 'tips'}, ...['Get a label maker, or a marker and some tape.', 'Have every dongle within reach, including the one in use now.', 'Monitoring pauses until you finish or stop.'].map(t => el('li', {textContent: t})))], {label: 'Start', go: async () => { clear(); await look(); }});
  const clear = () => screen(1, 'Unplug every dongle', [para('Unplug all of them from the server, and from the hub if you use one.'), waiting('')], {watch: l => { if (!l.length) plug(); else body.lastChild.textContent = l.length === 1 ? 'One is still plugged in.' : l.length + ' are still plugged in.'; }});
  const plug = () => screen(1, `Plug in ${done.length ? 'the next dongle' : 'the first dongle'}`, [para('Plug in ', strong('only one'), done.length ? ', one you have not labeled yet.' : '. Start with the one that is on your main antenna.'), waiting('Waiting for a dongle')],
    {alt: done.length ? all : null, altLabel: 'That was the last one', watch: l => { if (l.length === 1) name(l[0]); else body.lastChild.textContent = l.length ? 'More than one is plugged in. Leave only one.' : 'Waiting for a dongle'; }});
  function name(x) {
    const again = done.find(y => y.serial === x.serial);
    if (again) return screen(1, `This one is already labeled ${x.serial}`, [para('Unplug it and plug in a different one.')], {watch: l => { if (!l.length) plug(); }, alt: all, altLabel: 'That was the last one'});
    const own = x.serial && !/^0*1?$/.test(x.serial) && /^[A-Za-z0-9]{3,16}$/.test(x.serial) && !/^[0-9]{1,7}$/.test(x.serial), i = el('input', {value: own ? x.serial : suggest(), maxLength: 16, autocapitalize: 'characters', spellcheck: false});
    screen(1, 'Found it', [para(`${x.name}, serial number now ${x.serial || 'none'}.`), el('label', {}, 'New serial number, also what you write on it ', i), el('p', {className: 'hint', textContent: own ? 'This one already has its own serial number. Keep it, or type a new one.' : '3 to 16 letters and digits. Short is easier to write.'})], {label: own ? 'Use this' : 'Save to the dongle', watch: l => { if (!l.length) plug(); }, go: async () => {
      const serial = i.value.trim(); if (taken().has(serial)) throw new Error('You already used that one. Pick another.');
      if (!/^[A-Za-z0-9]{3,16}$/.test(serial) || /^[0-9]{1,7}$/.test(serial)) throw new Error('Use 3 to 16 letters and digits, with at least one letter unless it is 8 digits or longer.');
      tick = null; if (serial !== x.serial) await api('dongles/serial', {serial}); done.push({serial, name: x.name, wrote: serial !== x.serial}); mark(serial);
    }});
    i.select();
  }
  const mark = serial => screen(1, `Write ${serial} on it`, [el('div', {className: 'sticker', textContent: serial}), para('Label it now, before you unplug it, so they cannot get mixed up. Then unplug it.'), waiting('Waiting for you to unplug it')], {watch: l => { if (!l.length) plug(); }});
  function all() {
    const rows = done.map(x => el('li', {}, el('b', {textContent: x.serial}), el('span')));
    screen(2, `Plug ${done.length > 1 ? 'them all' : 'it'} back in`, [para('Put each one where it will stay, with its antenna connected.'), el('ul', {className: 'keys'}, ...rows), waiting('')], {watch: l => {
      done.forEach((x, k) => rows[k].lastChild.textContent = l.some(y => y.serial === x.serial) ? 'Found' : 'Not plugged in yet');
      const odd = l.filter(y => !done.some(x => x.serial === y.serial)), missing = done.filter(x => !l.some(y => y.serial === x.serial));
      body.lastChild.textContent = odd.length ? `One dongle shows ${odd[0].serial || 'no serial number'}, which is not one you labeled. If you just wrote it, unplug it and plug it back in.` : missing.length ? 'If one does not show up, try another port, and check that its switch on the hub is on.' : 'All here.';
      if (!missing.length && !odd.length) assign();
    }, alt: done.length < 4 ? plugMore : null, altLabel: 'Label another one'});
  }
  const plugMore = () => clear();
  function assign() {
    const old = S.receivers.filter(r => r.source === 'rtl'), hears = r => S.channels.filter(c => c.receiver === r.id && c.enabled).map(c => c.name).join(', ');
    const picks = done.map((x, k) => { const s = el('select', {}, ...old.map(r => el('option', {value: r.id, textContent: hears(r) ? 'Hears ' + hears(r) : 'Receiver with no channels yet'})), el('option', {value: '0', textContent: 'A new receiver'}), el('option', {value: '', textContent: 'Do not use it'})); s.value = old[k] ? old[k].id : '0'; return s; });
    screen(2, 'Which one hears what?', [para('Match each dongle to its job. Go by the antenna it is connected to.'), ...done.map((x, k) => el('label', {}, x.serial, picks[k]))], {label: 'Finish', go: async () => {
      await api('dongles/finish', {dongles: done.map((x, k) => ({serial: x.serial, receiver: picks[k].value === '' ? null : +picks[k].value}))}); finished();
    }});
  }
  const finished = () => { live = false; complete = true; clearTimeout(timer); screen(3, 'All set', [para('Monitoring is running again. Each dongle keeps its job from now on, even if you move it to another port.'), ...(S.channels.length ? [para('To move a channel to a new receiver, edit it under Channels.')] : [])], {}); stop.textContent = 'Close'; };
  stop.textContent = 'Stop'; intro(); d.showModal();
}
$('#label').onclick = labelDongles;

// ---- keys
const TYPES = {aes256: ['AES-256', 64], des: ['DES-OFB / DES-XL', 16], adp: ['ADP / ARC4', 10]};
async function drawKeys() {
  drawRing(); for (const b of ['#addkey', '#keys-file']) $(b).disabled = ring.locked; $('#keybox .file').hidden = ring.locked;
  $('#keywrap').hidden = !keys.length; $('#keys-empty').hidden = !!keys.length;
  const cell = (l, v) => { const t = el('td', {textContent: v}); t.dataset.l = l; return t; };
  $('#keys').replaceChildren(...keys.map(k => {
    const edit = el('button', {type: 'button', textContent: 'Edit'}), rm = el('button', {type: 'button', textContent: 'Remove'});
    edit.disabled = rm.disabled = ring.locked; edit.onclick = () => keyDialog(k);
    rm.onclick = guard(async () => { if (!confirm(`Remove ${k.label || 'key ' + k.kid}? Calls using it will be muted until you enter it again.`)) return; await api('keys/remove', {kid: k.kid}); await init(); toast('Key removed'); });
    return el('tr', {}, el('td', {}, k.label || 'No name', ...(k.have ? [] : [el('small', {className: 'nokey', textContent: ring.locked ? 'Locked' : 'Enter it again'})])), cell('Hex', k.kid), cell('Decimal', parseInt(k.kid, 16)), cell('Type', TYPES[k.type][0]), cell('Calls', k.calls), cell('Last', k.last ? when(k.last) : 'Never'), el('td', {}, edit, rm));
  }));
}
// ---- how keys are kept
let ring = {mode: 'open'};
function drawRing() {
  const u = $('#f-unlock'), f = $('#f-ring'); u.hidden = !ring.locked; f.hidden = ring.locked;
  $('#unlock-why').textContent = `Encrypted calls are logged but not heard or recorded until you unlock the keys. They lock after every reboot or power cut.${ring.sealed ? ` ${ring.sealed.toLocaleString()} saved recording${ring.sealed > 1 ? 's' : ''} of encrypted calls cannot be played until then.` : ''}${ring.mode === 'memory' ? ' Then enter the keys again, because they were in memory only.' : ''}` + (ring.loose ? ` ${ring.loose} restored key${ring.loose > 1 ? 's are' : ' is'} still stored without a lock until then.` : '');
  if (!f.dirty) f.elements.mode.value = ring.mode; $('#ring-swap').hidden = !ring.swap;
  const busy = ring.mode === 'open' ? ring.sealed : ring.unsealed, w = $('#ring-work'); w.hidden = !busy; w.textContent = busy ? `${ring.mode === 'open' ? 'Decrypting' : 'Encrypting'} recordings of encrypted calls: ${busy.toLocaleString()} to go. This runs by itself.` : '';
  $('#keys-lock').hidden = ring.mode === 'open'; ringParts();
}
function ringParts() {
  const f = $('#f-ring'), to = f.elements.mode.value, was = ring.mode; f.dirty = to !== was || ['current', 'passphrase', 'again'].some(n => f.elements[n].value);
  const now = was !== 'open', fresh = to !== 'open'; $('#ring-current').hidden = !now; f.querySelectorAll('.ring-new').forEach(e => e.hidden = !fresh);
  for (const [n, on] of [['current', now], ['passphrase', fresh], ['again', fresh]]) f.elements[n].required = on; f.elements.passphrase.disabled = f.elements.again.disabled = !fresh;
  $('#ring-phrases').hidden = !now && !fresh; $('#ring-card').hidden = !(was === 'open' && to !== 'open');
  const b = $('#ring-save'); b.hidden = to === was && !now; b.textContent = to !== was ? 'Save' : 'Change passphrase'; $('#ring-phrases').hidden ||= to === was && !now;
}
$('#f-ring').addEventListener('input', ringParts);
onForm('#f-ring', async f => {
  const e = f.elements; if (e.mode.value !== 'open' && e.passphrase.value !== e.again.value) throw new Error('The two new passphrases are not the same.');
  if (e.mode.value === 'open' && !confirm('Store the keys as a file, and decrypt the saved recordings and transcripts? Anyone with the disk can read them then.')) return;
  await api('keys/mode', {mode: e.mode.value, current: e.current.value, passphrase: e.passphrase.value}); f.reset(); f.dirty = false; await init(); toast(ring.mode === 'locked' ? 'The keys are locked with your passphrase' : ring.mode === 'memory' ? 'The keys are kept in memory only, and recordings are locked with your passphrase' : 'The keys are kept as a file');
});
onForm('#f-unlock', async f => { await api('keys/unlock', {passphrase: f.elements.passphrase.value}); f.reset(); await init(); toast('Keys unlocked'); });
$('#keys-reset').onclick = guard(async () => { if (!confirm(`Throw away the locked keys${ring.sealed ? ` and delete ${ring.sealed.toLocaleString()} recording${ring.sealed > 1 ? 's' : ''} of encrypted calls with their transcripts` : ''}? Nobody can open them without the passphrase. This cannot be undone. You will have to enter every key again.`)) return; await api('keys/reset', {}); await init(); toast('Locked keys removed'); });
$('#keys-lock').onclick = guard(async () => { if (!confirm(ring.mode === 'memory' ? 'Lock now? Every key is cleared from memory, so after unlocking you have to enter them again.' : 'Lock now? Encrypted calls are muted and their recordings cannot be played until someone types the passphrase.')) return; await api('keys/lock', {}); await init(); toast('Locked'); });
// The two ID boxes always show the same number, so a wrong guess about hex or decimal is visible at once.
function keyDialog(k = {}) {
  const d = $('#key-dialog'), f = d.querySelector('form'), e = f.elements, err = f.querySelector('.err'), editing = !!k.key || (k.kid && keys.some(x => x.kid === k.kid));
  f.reset(); err.textContent = ''; e.key.type = 'password';
  $('#key-title').textContent = editing ? 'Edit key' : 'Add key'; $('#key-another').hidden = editing;
  $('#key-label').textContent = editing ? k.have === false ? 'Key (it is no longer in memory)' : 'New key (leave blank to keep the current one)' : 'Key';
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
$('#keys-file').onchange = guard(async e => {
  const file = e.target.files[0]; if (!file) return;
  e.target.value = '';
  if (/\.ekc$/i.test(file.name)) {
    if (file.size > 7e5) throw new Error('That file is too large for a key container.');
    const ekc = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result.split(',')[1] || ''); r.onerror = () => no(new Error('The file could not be read.')); r.readAsDataURL(file); });
    let rows, what; const d = $('#ekc-dialog'), f = d.querySelector('form'); f.reset(); f.querySelector('.err').textContent = ''; f.querySelector('h2').textContent = 'Open ' + file.name; f.querySelector('.cancel').onclick = () => d.close();
    onForm(f, async () => { what = {ekc, password: f.elements.password.value}; ({rows} = await api('keys/import', what)); f.reset(); d.close(); showImport(rows, what, 'Key'); });
    return d.showModal();
  }
  const csv = await file.text(), {rows} = await api('keys/import', {csv}); showImport(rows, {csv}, 'Line');
});
function showImport(rows, what, unit) {
  const count = r => rows.filter(x => x.result === r).length, s = (n, w) => `${n} ${w}${n === 1 ? '' : 's'}`;
  const good = rows.filter(r => ['new', 'replaced', 'renamed'].includes(r.result)).length, bad = count('error');
  const f = openDialog('#import-dialog', 'Import keys', async () => { await api('keys/import', {...what, save: true}); toast(s(good, 'key') + ' imported'); });
  const RESULT = {new: 'New', same: 'Already loaded', renamed: 'New name', replaced: 'Replaces the key loaded now', example: 'Example, skipped', error: ''};
  $('#import-sum').textContent = !good ? bad ? 'Nothing to import. See why below.' : count('example') === rows.length ? 'This is the sample file with nothing filled in yet.' : 'Every key in this file is already loaded.' : s(good, 'key') + ' ready to import.' + (bad ? ` ${s(bad, unit.toLowerCase())} will be skipped, see why below.` : '');
  $('#import-rows').replaceChildren(...rows.map(r => el('tr', {className: r.result}, el('td', {textContent: unit + ' ' + r.line}), el('td', {textContent: r.name || 'No name'}), el('td', {textContent: r.kid ? `${r.kid} (${parseInt(r.kid, 16)})` : ''}), el('td', {textContent: TYPES[r.type]?.[0] || ''}), el('td', {textContent: r.why || RESULT[r.result]}))));
  $('#import-hint').textContent = 'Key values are never shown. ' + (what.ekc ? 'The key container itself is not kept.' : 'The file still holds your keys in plain text, so delete it when you are done.');
  f.querySelector('.primary').hidden = !good; f.querySelector('.primary').textContent = 'Import ' + s(good, 'key');
}
$('#ekc-dialog').addEventListener('close', () => $('#ekc-dialog form').reset());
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

// ---- system tasks
const TASKS = {check: 'Checking GitHub for updates', update: 'Updating ConvWatch', rollback: 'Going back to the earlier version', 'tunnel-forget': 'Removing the tunnel token', 'rtl-driver': 'Repairing the RTL-SDR driver', 'serial-setup': 'Setting up the GPIO serial port', reboot: 'Restarting the server', 'tunnel-on': 'Starting the Cloudflare tunnel', 'tunnel-off': 'Turning off the tunnel'};
const timeLeft = s => s == null ? 'Working out how long this takes' : s < 10 ? 'A few seconds left' : s < 55 ? 'Under a minute left' : `About ${Math.max(1, Math.round(s / 60))} min left`;
function drawAdmin(a) {
  drawAdmin.last = a; drawVersion();
  const back = $('#goback'); back.hidden = !a.back; if (a.back) back.textContent = `Go back to ${a.back.release && a.back.release !== drawNotes.version ? 'version ' + a.back.release : 'the build of ' + a.back.version}`;
  const busy = a.requested || (a.state === 'running' && a.action), box = $('#task'), failed = a.state === 'failed', p = busy && a.progress, away = p?.step === 'restart';
  const what = TASKS[a.requested || a.action] || 'Working';
  watchTask.busy = !!busy; box.hidden = !busy && !failed && !a.reboot;
  $('#task-title').textContent = busy ? what : failed ? 'Last system task failed' : 'Restart needed';
  $('#task-text').textContent = away ? 'Almost done. ConvWatch is restarting now, so this page goes quiet for a few seconds. It comes back by itself.'
    : p ? `${p.pct}%. ${timeLeft(p.left)}. You can leave this page, the work continues on the server.` : busy ? 'Starting. You can leave this page, the work continues on the server.' : failed ? a.message || 'Open the details below to see why.' : 'The server must restart to finish.';
  const pct = p ? p.pct : 0, bar = $('#task-bar'); bar.hidden = !busy; bar.firstChild.style.width = pct + '%'; bar.setAttribute('aria-valuenow', pct); bar.classList.toggle('wait', !p);
  $('#task-steps').replaceChildren(...(p ? p.steps : []).map(s => el('li', {className: s.took != null ? 'done' : s.id === p.step ? 'now' : ''}, s.title, el('small', {textContent: s.took != null ? s.took ? secs(s.took * 1000) : '' : s.id === p.step && p.count ? s.id === 'download' ? p.count.map(n => (n / 1e6).toFixed(1)).join(' of ') + ' MB' : `${p.count[0]} of ${p.count[1]} files` : ''}))));
  const strip = $('#strip'); strip.hidden = !busy; strip.children[0].textContent = what; strip.children[1].textContent = away ? 'Restarting. This page comes back by itself.' : p ? `${pct}%, ${timeLeft(p.left).toLowerCase()}` : 'Starting'; strip.children[2].style.width = pct + '%';
  box.querySelector(':scope>button')?.remove();
  if (!busy && a.reboot) { const b = el('button', {className: 'primary', textContent: 'Restart the server'}); b.style.justifySelf = 'start'; b.onclick = guard(async () => { if (confirm('Restart the server now? Monitoring stops for a minute or two.')) await task('reboot'); }); $('#task-text').after(b); }
  $('#task-details').hidden = !a.log || (!busy && !failed); for (const b of [$('#f-update .primary'), $('#check'), back]) b.disabled = !!busy; if (failed) $('#task-details').open = true; $('#task-log').textContent = a.log || ''; $('#task-log').scrollTop = 1e9;
  return busy;
}
async function task(action) { await api('admin', {action}); drawAdmin({...await api('admin'), requested: action}); watchTask(); }
function watchTask() {
  clearTimeout(watchTask.t);
  watchTask.t = setTimeout(async () => { try { const a = await api('admin'); if (watchTask.v && a.version !== watchTask.v) { try { sessionStorage.setItem('updated', a.action === 'rollback' || a.requested === 'rollback' ? 'back' : '1'); } catch {} location.hash = 'settings/updates'; return location.reload(); } if (!drawAdmin(a)) { toast(a.state === 'failed' ? 'That did not work. Details are under Settings.' : 'Done'); await init(); return refreshSettings(); } } catch {} watchTask(); }, 1200);
}


// ---- users and roles
function handOut(text, value) { const b = $('#handout'); b.hidden = false; b.querySelector('span').textContent = text; b.querySelector('input').value = value; b.querySelector('input').select(); b.querySelector('button').onclick = guard(async () => { await navigator.clipboard.writeText(value); toast('Copied'); }); }
function drawPeople(d) {
  const role = id => d.roles.find(r => r.id === id), HOW = {password: 'with a password', passkey: 'with a passkey', code: 'with a code'};
  $('#userlist').replaceChildren(...d.users.map(u => {
    const code = d.codes.find(c => c.user === u.id), n = d.passkeys.filter(p => p.user === u.id).length, btn = [];
    if (!u.off && !role(u.role)?.admin && S.public_host) btn.push(code ? button('Cancel code', async () => { await api('codes/cancel', {user: u.id}); await init(); }) : button('Access code', () => makeCode(u)));
    if (!u.off && S.public_host) btn.push(button('Passkey link', async () => handOut(`${u.name}: open this link on the device to add, within 15 minutes. It works once.`, (await api('passkeys/link', {user: u.id})).link)));
    btn.push(button('Edit', () => editUser(u)));
    return item(u.name + (u.id === me.id ? ' (you)' : ''), [[u.off ? 'Turned off' : role(u.role)?.name || 'No role', n ? `${n} passkey${n > 1 ? 's' : ''}` : '', u.password ? '' : 'no password'].filter(Boolean).join(', '), (u.seen ? `Last signed in ${when(u.seen)} ${HOW[u.how] || ''}` : 'Never signed in') + (code ? `. Code waiting until ${when(code.exp)}` : '')], u.off ? 'off' : '', ...btn);
  }));
  $('#rolelist').replaceChildren(...d.roles.map(r => {
    const lim = (v, one, many) => v == null ? '' : v.length ? `${v.length} ${v.length > 1 ? many : one}` : `no ${many}`;
    const text = r.fixed ? 'Everything, including keys, users and settings' : [r.perms.map(p => d.perms[p].toLowerCase()).join(', ') || 'nothing yet', ['channels', 'tgs', 'keys'].some(k => r[k] != null) ? 'Limited to ' + [lim(r.channels, 'channel', 'channels'), lim(r.tgs, 'talkgroup', 'talkgroups'), lim(r.keys, 'key', 'keys')].filter(Boolean).join(', ') : ''].filter(Boolean);
    return item(r.name, text, '', ...(r.fixed ? [] : [button('Edit', () => editRole(r))]));
  }));
}
function editUser(u) {
  const f = openDialog('#user-dialog', u ? 'Edit user' : 'Add user', async f => {
    const o = read(f), r = await api('users', {...o, id: u?.id || ''}); toast('User saved'); return void r;
  }, u && u.id !== me.id ? async () => { if (!confirm(`Remove ${u.name}? They are signed out at once and their passkeys stop working.`)) return false; await api('users/remove', {id: u.id}); } : null);
  f.elements.role.replaceChildren(...last.roles.map(r => el('option', {value: r.id, textContent: r.name}))); fill(f, {role: 'listener', off: false, ...u, password: ''});
  f.querySelector('.pwlabel').textContent = !u ? 'Password (leave blank for remote sign-in only)' : u.password ? 'New password (leave blank to keep the current one)' : 'Password (leave blank for remote sign-in only)';
  f.elements.off.parentElement.hidden = !u || u.id === me.id;
}
function makeCode(u) {
  openDialog('#code-dialog', 'Access code for ' + u.name, async f => {
    const r = await api('codes/new', {user: u.id, minutes: +f.elements.minutes.value}); await init();
    handOut(`One-time code for ${u.name}, to use at ${r.url}. It is shown only now.`, r.code.slice(0, 3) + ' ' + r.code.slice(3));
  });
}
async function editRole(r) {
  const heard = await api('talkgroups');
  const f = openDialog('#role-dialog', r ? 'Edit role' : 'Add role', async f => {
    const o = {id: r?.id || '', name: f.elements.name.value, perms: [...f.querySelectorAll('.perms :checked')].map(i => i.value)};
    for (const s of f.querySelectorAll('[data-scope]')) {
      const v = [...s.querySelectorAll('.checks :checked')].map(i => i.value), more = s.querySelector('.extra input')?.value.split(/[\s,]+/).filter(Boolean) || [];
      if (more.some(x => !/^\d+$/.test(x))) throw new Error('Talkgroup IDs are numbers, separated by commas.');
      o[s.dataset.scope] = s.querySelector('.all').checked ? null : [...v, ...more];
    }
    await api('roles', o); toast('Role saved');
  }, r && !r.builtin ? async () => { if (!confirm(`Remove the role ${r.name}?`)) return false; await api('roles/remove', {id: r.id}); } : null);
  f.elements.name.value = r?.name || '';
  const tick = (value, text, on) => el('label', {className: 'check'}, el('input', {type: 'checkbox', value, checked: on}), ' ' + text);
  f.querySelector('.perms').replaceChildren(...Object.entries(last.perms).map(([k, t]) => tick(k, t, r ? r.perms.includes(k) : ['live', 'recordings', 'clear'].includes(k))));
  const lists = {channels: S.channels.map(c => [c.id, c.name]), tgs: heard.sort((a, b) => a.id - b.id).map(t => [t.id, names.tg[t.id] ? `${names.tg[t.id]} (${t.id})` : t.id]), keys: [...keys.map(k => [k.kid, k.label || 'Key ' + k.kid]), ['BP', 'DMR basic privacy']]};
  for (const s of f.querySelectorAll('[data-scope]')) {
    const have = r?.[s.dataset.scope] ?? null, all = s.querySelector('.all'), list = lists[s.dataset.scope], extra = s.querySelector('.extra');
    s.querySelector('.checks').replaceChildren(...list.map(([v, t]) => tick(v, t, !!have?.map(String).includes(String(v)))));
    if (extra) extra.querySelector('input').value = (have || []).filter(v => !list.some(x => String(x[0]) === String(v))).join(', ');
    const shape = () => { s.querySelector('.checks').hidden = all.checked; if (extra) extra.hidden = all.checked; }; all.checked = have === null; all.onchange = shape; shape();
  }
}
$('#adduser').onclick = () => editUser(); $('#addrole').onclick = guard(() => editRole());

// ---- signaling log
const sq = extra => new URLSearchParams({...Object.fromEntries(new FormData($('#sig-filters'))), ...extra});
let sigOldest = null, sigShown = 0;
function sigRow(r) {
  const t = el('td', {}, el('b', {textContent: r.title})), from = el('td'), to = el('td'), type = r.kind === 'MDC' ? 'mdc' : 'radio';
  if (r.confidence) { const c = el('span', {className: 'tag t-dim', textContent: r.confidence + ' confidence', title: r.basis}); t.append(' ', c, el('small', {textContent: r.basis})); }
  if (!r.crc) t.append(' ', el('span', {className: 'tag t-no', textContent: 'CRC failed'}));
  if (r.call_id) t.append(el('small', {textContent: 'Followed by a voice call from the same radio'}));
  if (r.src) { from.append(idButton(type, r.src)); if (names[type][r.src]) from.append(el('small', {textContent: showId(type, r.src)})); }
  if (r.tgt) to.append(idButton(r.to_radio ? type : 'tg', r.tgt));
  const facts = [r.kind, r.op != null ? 'opcode ' + hex(r.op, 2) : '', r.maker && r.maker !== 'Standard' ? r.maker : r.mfid > 1 ? 'maker ' + hex(r.mfid, 2) : '', r.nac != null ? 'NAC ' + hex(r.nac, 3) : '', r.slot ? 'slot ' + r.slot : '', S.channels.length > 1 ? chanName(r.chan) : '', r.times > 1 ? 'sent ' + r.times + ' times' : ''].filter(Boolean).join(', ');
  from.dataset.l = 'From'; to.dataset.l = 'To';
  const tr = el('tr', {}, el('td', {textContent: when(r.at)}), t, from, to, el('td', {}, el('small', {textContent: facts}), ...(r.raw ? [el('code', {textContent: r.raw.replace(/(..)(?=.)/g, /\s/.test(r.raw) || r.kind === 'Tones' ? '$1' : '$1 ')})] : [])));
  tr.dataset.id = r.id; return tr;
}
async function loadSignals(more) {
  if (!more && sigShown > 100) return;  // someone is reading further down
  const rows = await api('signals?' + sq(more ? {before: sigOldest} : {})), body = $('#signals');
  if (!more) { body.replaceChildren(); sigShown = 0; }
  body.append(...rows.map(sigRow)); sigShown += rows.length; if (rows.length) sigOldest = rows.at(-1).id;
  if (!more) await drawDmr(rows.length);
  $('#sig-more').hidden = rows.length < 100; $('#sigwrap').hidden = !sigShown; $('#sig-empty').hidden = !!sigShown; $('#sig-export').href = 'api/signals.csv?' + sq();
}
// An empty list can mean a quiet repeater or a channel that cannot hear DMR signaling at all. Say which.
async function drawDmr(any) {
  const f = $('#sig-filters'), box = $('#sig-dmr'), on = f.show.value === 'dmr' || f.show.value === 'signaling' && !any; box.hidden = !on; if (!on) return;
  const rows = (await api('signals/dmr')).filter(r => !f.chan.value || r.chan === +f.chan.value), chan = f.chan.value && chanOf(+f.chan.value);
  box.replaceChildren(...rows.map(r => el('p', {textContent: `${chanName(r.chan)}: ` + (r.n ? `${r.n.toLocaleString()} DMR control blocks heard, the last one ${when(r.last)}.` + (r.routine ? ` ${r.routine.toLocaleString()} were repeater housekeeping.` : '')
    : r.calls ? `DMR calls come in, but ConvWatch has not heard a control block yet.` : 'no DMR heard yet.')})),
    ...(!rows.length ? [el('p', {textContent: (chan ? chan.name + ' is' : 'No channel is') + (chan ? ' not set to DMR' : ' set to DMR') + ', so no DMR signaling can show. Set the channel type to DMR under Channels.'})] : [el('p', {textContent: 'To test, send a private alert or a radio check from one DMR radio to another. It should show here within a few seconds.'})]));
}
$('#sig-filters').oninput = () => { sigShown = 0; clearTimeout(loadSignals.t); loadSignals.t = setTimeout(guard(() => loadSignals()), 250); };
$('#sig-filters').onsubmit = e => e.preventDefault(); $('#sig-more').onclick = guard(() => loadSignals(true));
$('#showlog').onclick = guard(async () => { const p = $('#log'); p.textContent = (await api('log?chan=' + $('#log-chan').value)).lines.join('\n') || 'The log is empty.'; p.hidden = false; p.scrollTop = p.scrollHeight; });

// ---- the smaller forms
const saveSettings = async (f, msg) => { S = await api('settings', read(f)); fill(f, S); toast(msg); };
onForm('#f-store', f => saveSettings(f, 'Limits saved')); onForm('#f-scan', f => saveSettings(f, 'Scanning saved'));
const lookForm = $('#f-look'), sameTint = $('#tint-same'), lookNow = () => ({accent: lookForm.accent.value, theme: lookForm.theme.value, color: lookForm.color.value, tint: sameTint.checked ? '' : lookForm.tint.value});
function drawPickers() {
  $('#own-colors').hidden = lookForm.accent.value !== 'custom'; $('#preset-hint').hidden = lookForm.accent.value === 'custom';
  if (sameTint.checked) lookForm.tint.value = lookForm.color.value; lookForm.tint.disabled = $('#tint-hex').disabled = sameTint.checked;
  for (const k of ['color', 'tint']) { const i = $(`#${k}-hex`); if (document.activeElement !== i) i.value = lookForm[k].value; } $('#color-warn').hidden = !nearAlarm(lookForm.color.value);
}
onForm('#f-look', async f => { S = await api('settings', {department: f.department.value, ...lookNow()}); setLook({...applyLook.last, department: S.department, accent: S.accent, color: S.color, tint: S.tint, theme: S.theme}); toast('Appearance saved'); });
lookForm.oninput = e => {
  if (e.target.type === 'file' || e.target.name === 'department') return;
  const m = e.target.id.match(/^(color|tint)-hex$/); if (m) { const v = '#' + e.target.value.trim().replace(/^#/, '').toLowerCase(); if (!/^#[0-9a-f]{6}$/.test(v)) return; lookForm[m[1]].value = v; }
  drawPickers(); applyLook({...applyLook.last, ...lookNow()});
};
for (const k of ['color', 'tint']) $(`#${k}-hex`).onblur = () => drawPickers();
$('#my-look').onchange = guard(async e => { const style = e.target.value; await api('look', {style}); me.style = style; setLook({...applyLook.last, style}); dock(); toast(style === 'new' ? 'New look is on' : 'Back to Classic'); });
$('#logo-file').onchange = async e => {
  const file = e.target.files[0], err = $('#f-look .err'); err.textContent = ''; if (!file) return;
  try { const image = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result); r.onerror = no; r.readAsDataURL(file); }); setLook((await api('logo', {image})).look); toast('Logo saved'); } catch (x) { err.textContent = x.message || 'That file could not be read.'; } e.target.value = '';
};
$('#logo-remove').onclick = guard(async () => { setLook((await api('logo', {})).look); toast('Logo removed'); });
onForm('#f-pass', async f => { await api('password', read(f)); f.reset(); toast('Password changed'); });
onForm('#f-public', async f => {
  const to = f.public_host.value.trim().toLowerCase().replace(/^https?:\/\/|\/.*$/g, ''), moved = S.public_host && to !== S.public_host;
  if (moved && !confirm(`Change the address to ${to}? Every passkey stops working, because passkeys belong to the old address.${last.public ? ' You are signed in through it now, so this page stops too. To get back in you need the server\'s own network.' : ''}`)) return;
  await api('tunnel', {...read(f), on: true}); f.token.value = ''; await init(); watchTask(); toast('Turning on. The bar at the top shows how far it is.'); });
const drawPublic = onSwitch($('#f-public'), () => ['on', 'down'].includes(last.admin.tunnel), async () => {
  if (!confirm(last.public ? 'Turn off remote access? You are using it right now, so this page stops working. It can only be turned on again from the server\'s own network.' : 'Turn off remote access? The address and token are kept for when you turn it on again.')) return false;
  await api('tunnel', {on: false}); watchTask(); toast('Turning off. Its settings are kept.');
});
$('#tunnel-forget').onclick = guard(async () => { if (confirm('Remove the saved tunnel token from this computer? To turn remote access on again you need to copy it from Cloudflare once more.')) await task('tunnel-forget'); });
onForm('#f-update', () => task('update'));
$('#check').onclick = guard(() => task('check'));
function drawVersion() {
  const a = drawAdmin.last || {}, v = drawNotes.version; $('#ver').replaceChildren(el('b', {textContent: v ? 'Version ' + v : 'Version'}), (v ? ', ' : ' ') + `build ${a.version || 'unknown'}.` + (a.checked ? ` Last checked ${when(a.checked)}.` : ''));
}
async function drawNotes() {
  const {notes, version} = await api('notes'); drawNotes.version = version; drawAdmin(drawAdmin.last || last.admin);
  const fresh = notes.filter(n => n.available), box = (n, open) => el('details', {className: n.available ? 'fresh' : '', open}, el('summary', {}, el('b', {textContent: 'Version ' + n.version}), ` ${n.date} `, ...(n.available ? [el('span', {className: 'tag t-ok', textContent: 'Not installed yet'})] : n.version === version ? [el('span', {className: 'tag t-dim', textContent: 'Installed'})] : [])),
    el('ul', {}, ...n.items.map(t => { const m = t.match(/^(New|Fixed|Changed): (.*)$/s); return el('li', {}, ...(m ? [el('b', {textContent: m[1]}), ' ' + m[2]] : [t])); })));
  const now = notes.filter(n => n.available || n.version === version), old = notes.filter(n => !now.includes(n));
  $('#notes').replaceChildren(...now.map((n, i) => box(n, !i)), ...(old.length ? [el('details', {className: 'older'}, el('summary', {}, el('b', {textContent: 'Older versions'}), ` ${old.at(-1).version} to ${old[0].version}`), el('div', {className: 'items'}, ...old.map(n => box(n, false))))] : []));
  $('#avail').textContent = fresh.length ? `Version ${fresh[0].version} is ready to install.` : last.admin.behind ? 'A small update is ready to install.' : last.admin.checked ? 'You have the newest version.' : '';
}
// What the installer did, kept on the server so it is still here after the page or the whole computer restarts.
const DID = {install: 'Installed', update: 'Updated', check: 'Looked for updates', rollback: 'Went back', 'rtl-driver': 'Repaired the RTL-SDR driver', 'serial-setup': 'Set up the serial port', 'tunnel-on': 'Turned on the tunnel', 'tunnel-off': 'Turned off the tunnel', 'tunnel-forget': 'Removed the tunnel token'};
async function drawRuns() {
  const runs = await api('tasks'), wide = r => r.before && r.after && r.before !== r.after, busy = watchTask.busy;
  const title = r => r.state !== 'done' ? ({update: 'Update', rollback: 'Rollback', check: 'Check for updates', install: 'Install'}[r.action] || DID[r.action] || 'System task') : r.action === 'update' && r.before && !wide(r) && r.ended - r.began < 20 ? 'Updated, no new version number' : (DID[r.action] || 'System task') + (wide(r) ? ` from ${r.before} to ${r.after}` : '');
  const row = r => {
    const pre = el('pre', {tabIndex: 0, textContent: 'Loading'}), copy = button('Copy', async () => { await navigator.clipboard.writeText(pre.textContent); toast('Copied'); }), took = r.ended ? r.ended - r.began : 0;
    const box = el('details', {}, el('summary', {}, el('b', {textContent: title(r)}), ' ', ...(r.state === 'done' ? [] : [el('span', {className: 'tag t-no', textContent: r.state === 'failed' ? 'Failed' : 'Interrupted'}), ' ']), el('small', {textContent: when(r.ended || r.began) + (took > 1 ? `, took ${took < 90 ? took + ' s' : Math.round(took / 60) + ' min'}` : '')})), ...(r.message && r.state !== 'done' ? [el('p', {className: 'err', textContent: r.message})] : []), pre, el('div', {className: 'row'}, copy));
    box.ontoggle = guard(async () => { if (!box.open || pre.done) return; pre.textContent = (await api('tasks?id=' + r.id)).text.trim() || 'Nothing was written.'; pre.done = true; pre.scrollTop = 1e9; }); return box;
  };
  const first = runs.slice(0, 3).map(row), rest = runs.slice(3).map(row);
  $('#runs').replaceChildren(...first, ...(rest.length ? [el('details', {className: 'older'}, el('summary', {}, el('b', {textContent: 'Older logs'}), ` ${rest.length}`), el('div', {className: 'items'}, ...rest))] : [])); $('#runs-none').hidden = runs.length > 0;
  if (drawRuns.open && first.length && !busy) { first[0].open = true; drawRuns.open = false; }
}
$('#goback').onclick = () => {
  const b = drawAdmin.last.back, to = b.release && b.release !== drawNotes.version ? 'version ' + b.release : 'the build of ' + b.version, m = b.saved.match(/^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d)/), at = m ? new Date(+m[1], m[2] - 1, +m[3], +m[4], +m[5]).toLocaleString([], {month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit'}) : 'before the update';
  $('#back-when').textContent = `Channels, receivers and the other settings go back to how they were ${m ? 'on ' : ''}${at}, just before the update.`;
  const f = openDialog('#back-dialog', `Go back to ${to}?`, async () => { drawRuns.open = true; await task('rollback'); }); f.querySelector('.primary').textContent = 'Go back';
};
$('#f-update').auto_update.onchange = guard(async e => { S = await api('settings', {auto_update: e.target.checked}); toast(S.auto_update ? 'Nightly updates on' : 'Nightly updates off'); });
$('#showkey').onchange = e => $('#key-dialog form').elements.key.type = e.target.checked ? 'text' : 'password';
for (const b of document.querySelectorAll('.signout')) b.onclick = guard(async () => { await api('logout', {}); location.reload(); });
$('#restart').onclick = guard(async () => { await api('restart', {}); toast('Decoders restarting'); });
$('#addpass').onclick = guard(async () => {
  if (last.public) { try { await createPasskey((await api('passkeys/self', {})).token, ''); } catch (e) { throw new Error(pkError(e)); } await init(); return toast('Passkey saved on this device'); }
  $('#enroll-link').value = (await api('passkeys/link', {user: me.id})).link; $('#enroll').hidden = false; $('#enroll-link').select();
});
$('#copylink').onclick = guard(async () => { await navigator.clipboard.writeText($('#enroll-link').value); toast('Link copied'); });
function drawAccount(d) {
  $('#f-pass').hidden = !me.password; $('#f-pass h2').textContent = d.public ? 'Password for the local network' : 'Password'; $('#me-name').textContent = me.name; $('#my-look').value = me.style; $('#me-role').textContent = 'Role: ' + me.role;
  const mine = d.passkeys.filter(p => p.user === me.id);
  $('#passkeys').replaceChildren(...mine.map(p => el('li', {}, el('span', {textContent: `${p.name}, ` + (p.used ? 'last used ' + when(p.used) : 'not used yet')}), button('Remove', async () => { if (!confirm(`Remove "${p.name}"? That device is signed out at once.`)) return; await api('passkeys/remove', {id: p.id}); await init(); }))));
  const can = d.public || me.admin && S.public_host; $('#addpass').hidden = !can;
  $('#pk-none').textContent = mine.length ? '' : can ? 'None yet.' : me.admin ? 'Passkeys are for the public address. Set up remote access first.' : 'Passkeys are for the public address. Sign in there with a code, or ask the administrator for a link.';
}
function drawSettings(d) {
  ring = d.keyring || ring;
  if (last && last.locked !== d.locked) { for (const u of blobs.values()) u.then(x => URL.revokeObjectURL(x)).catch(() => {}); blobs.clear(); if (init.done) later(); }
  last = d; drawAccount(d); drawNeeds(d);
  if (!me.admin) return;
  drawExtras(d); drawChannelList(); $('#planbox').replaceChildren(...planText(d.plan, chanName)); drawReceivers(); drawKeys(); drawPeople(d);
  $('#f-scan').hidden = !d.plan.some(p => p.hops);
  const t = d.admin.tunnel; $('#f-public').public_host.value = S.public_host;
  $('#pub-state').textContent = t === 'on' ? `Tunnel is on for https://${S.public_host}. Signing in there needs a passkey or a one-time code.` : t === 'down' ? 'The tunnel is set up but not running. Run "sudo convwatch status" on the server.' : 'Off. This is optional. ConvWatch works fully on your own network without it.';
  const pub = $('#f-public'), saved = !!d.admin.tunnel_saved, off = !t || t === 'off'; if (!watchTask.busy && drawSettings.tunnel !== t) { pub.elements.on.checked = !off; drawPublic(); drawSettings.tunnel = t; }
  pub.token.placeholder = saved ? 'Saved. Leave blank to keep it.' : ''; $('#tunnel-forget').hidden = !off || !saved; pub.querySelector('.primary').textContent = off ? 'Turn on tunnel' : 'Save changes';
  if (!drawSettings.done) { fill($('#f-store'), S); fill($('#f-scan'), S); fill($('#f-update'), S); fill($('#f-look'), S); lookForm.accent.value = S.accent; sameTint.checked = !S.tint; if (!S.tint) lookForm.tint.value = S.color; drawPickers(); drawSettings.done = true; }
  watchTask.v ??= d.admin.version; if (drawAdmin(d.admin)) watchTask();
}

onForm('#login', async f => { await api('login', {username: f.username.value, password: f.password.value}); f.reset(); await enter(); });
init().then(() => { connect(); route(); try { if (sessionStorage.getItem('updated')) { const back = sessionStorage.getItem('updated') === 'back'; sessionStorage.removeItem('updated'); drawRuns.open = true; if (location.hash !== '#settings/updates') location.hash = 'settings/updates'; toast(back ? 'You are back on the earlier version.' : 'Update finished. What is new and the install log are on this page.'); } } catch {} }).catch(e => { if ($('#login').hidden && $('#passkey').hidden) document.body.prepend(el('p', {className: 'empty', textContent: 'Cannot reach ConvWatch: ' + e.message})); });
