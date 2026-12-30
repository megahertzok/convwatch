'use strict';
// ---- transcripts: the words light up as they are said, with a ball hopping from one to the next
const lyr = $('#lyrics'), ball = el('i', {className: 'ball'}), calm = matchMedia('(prefers-reduced-motion:reduce)');
let sung = [], ride = 0;
async function showWords(c) {
  const code = $('#pl-morse'); code.hidden = !c.morse; code.replaceChildren(...(c.morse ? [keyed(c)] : []));
  sung = []; lyr.hidden = true; const b = $('#pl-text'); b.hidden = !(me.admin && c.text == null); b.disabled = false; b.textContent = 'Transcribe';
  b.onclick = guard(async () => { b.disabled = true; const r = await api('transcribe', {ids: [c.id]}); b.textContent = r.waiting > 1 ? `Waiting, ${r.waiting - 1} ahead` : 'Listening'; showWords.wait = c.id; });
  if (!c.text) return;
  const words = await api('words?id=' + c.id); if (playingId !== c.id || !words.length) return;
  sung = words.map(([w, at, sure]) => { const s = el('span', {textContent: w, className: sure < .45 ? 'unsure' : ''}); s.dataset.w = w; if (sure < .45) s.title = 'Not sure about this one'; s.onclick = () => { $('#audio').currentTime = at / 1000; hop(); }; return {at, s}; });
  lyr.replaceChildren(ball, ...sung.flatMap(x => [x.s, ' '])); lyr.hidden = false; lyr.scrollTop = 0; hop();
}
function hop() {
  cancelAnimationFrame(ride); if (lyr.hidden || !sung.length) return;
  const a = $('#audio'), t = a.currentTime * 1000; let i = -1; while (i + 1 < sung.length && sung[i + 1].at <= t) i++;
  sung.forEach((x, k) => { x.s.classList.toggle('said', k < i); x.s.classList.toggle('now', k === i); });
  const cur = sung[Math.max(0, i)], next = sung[i + 1], mid = x => x.s.offsetLeft + x.s.offsetWidth / 2;
  // It rests on a word, then jumps so that it lands exactly when the next one starts.
  const flight = next ? Math.min(420, Math.max(90, next.at - (i < 0 ? 0 : cur.at))) : 1, f = next && i >= 0 ? Math.max(0, 1 - (next.at - t) / flight) : 0, sameLine = next && next.s.offsetTop === cur.s.offsetTop;
  const x = next && f ? mid(cur) + (mid(next) - mid(cur)) * f : mid(cur), y = (next && f && !sameLine ? cur.s.offsetTop + (next.s.offsetTop - cur.s.offsetTop) * f : cur.s.offsetTop) - 5 - (calm.matches ? 0 : 13 * 4 * f * (1 - f));
  ball.style.transform = `translate(${x}px,${y}px)`;
  const top = cur.s.offsetTop - 16; if (top < lyr.scrollTop || top + cur.s.offsetHeight + 16 > lyr.scrollTop + lyr.clientHeight) lyr.scrollTop = top;
  if (!a.paused) ride = requestAnimationFrame(hop);
}
for (const e of ['play', 'seeked', 'pause']) $('#audio').addEventListener(e, hop);
function wordsArrived(rows) { const c = rows.find(r => r.id === showWords.wait && r.text != null); if (c && playingId === c.id) { showWords.wait = 0; playingCall.text = c.text; if (!c.text) toast('No words were recognized in that one.'); guard(showWords)(playingCall); } }
const said = c => c.text ? el('q', {className: 'say', textContent: c.text}) : '';
// Morse code gets its own look everywhere, so nobody takes it for speech
const keyed = c => el('span', {className: 'morse'}, el('b', {}, el('i', {ariaHidden: 'true'}), 'Morse code'), el('span', {textContent: c.morse}));
const quote = c => c.morse ? el('span', {className: 'say both'}, keyed(c), said(c)) : said(c);

// ---- stars: kept until someone takes the star off
function star(c, list) {
  const all = list || [c], b = el('button', {type: 'button', className: 'play star'}, icon('star')), on = all.every(x => x.keep);
  b.setAttribute('aria-pressed', on); b.setAttribute('aria-label', 'Keep forever'); b.title = on ? 'Kept forever. Select to let it expire as usual.' : 'Keep forever'; b.disabled = !may('keep');
  b.onclick = guard(async () => { const to = !all.every(x => x.keep); await api('keep', {ids: all.slice(0, 500).map(x => x.id), on: to}); for (const x of all) x.keep = +to; b.setAttribute('aria-pressed', to); toast(to ? 'Kept forever' : 'It expires as usual again'); if (page === 'playback') drawReel(); });
  return b;
}
const FLAGS = {clear: 'Sent in the clear', encrypted: 'Should be clear', key: 'Wrong key', unknown: 'Unknown radio', keyword: 'Keyword'};

// ---- reports
const rf = $('#rep-filters'), dayStart = (d, add = 0) => new Date(d.getFullYear(), d.getMonth(), d.getDate() + add);
function reportRange() {
  const v = rf.range.value, now = new Date(), monday = dayStart(now, -((now.getDay() + 6) % 7)); $('#rep-day').hidden = v !== 'day';
  if (v === 'this') return [monday, dayStart(monday, 7)];
  if (v === 'last') return [dayStart(monday, -7), monday];
  if (v === '30') return [dayStart(now, -29), dayStart(now, 1)];
  const [y, m, d] = (rf.day.value || new Date(now - 6048e5).toISOString().slice(0, 10)).split('-').map(Number), pick = new Date(y, m - 1, d), start = dayStart(pick, -((pick.getDay() + 6) % 7));
  return [start, dayStart(start, 7)];
}
async function loadReport() {
  const [from, to] = reportRange(), r = await api(`report?from=${from / 1000}&to=${to / 1000}`), day = d => d.toLocaleDateString([], {month: 'short', day: 'numeric', year: 'numeric'});
  const card = (title, ...kids) => el('section', {className: 'card rep'}, el('h2', {textContent: title}), ...kids), t = r.total, b = r.before;
  const stat = (v, l, was) => { const pct = was ? Math.round((v[1] - was) / was * 100) : null; return el('div', {className: 'stat'}, el('b', {textContent: v[0]}), el('span', {textContent: l}), el('small', {textContent: pct == null ? '' : pct === 0 ? 'same as before' : `${Math.abs(pct)}% ${pct > 0 ? 'more' : 'less'} than before`})); };
  const chart = (rows, type) => { const top = Math.max(1, ...rows.map(x => x.calls)); return el('div', {className: 'ranks'}, ...rows.map(x => { const bar = el('i'); bar.style.width = x.calls / top * 100 + '%'; return el('div', {}, idButton(x.type || type, x.id), el('span', {}, bar), el('small', {textContent: `${x.calls} call${x.calls === 1 ? '' : 's'}, ${air(x.ms)}` + (x.radios ? `, ${x.radios} radio${x.radios === 1 ? '' : 's'}` : '')})); })); };
  const most = Math.max(1, ...r.grid.flat()), heat = el('div', {className: 'heat'}, el('span'), ...Array.from({length: 24}, (_, h) => el('small', {textContent: h % 6 ? '' : h + ':00'})),
    ...r.grid.flatMap((row, d) => [el('small', {textContent: 'Mon Tue Wed Thu Fri Sat Sun'.split(' ')[d]}), ...row.map((n, h) => { const i = el('i', {title: `${n} calls, ${h}:00 to ${h + 1}:00`}); i.style.setProperty('--n', n ? .15 + .85 * n / most : 0); return i; })]));
  heat.setAttribute('role', 'img'); heat.setAttribute('aria-label', `Calls by day and hour. The busiest hour had ${most === 1 && !t.calls ? 0 : most}.`);
  const flagged = Object.entries(r.flags).filter(x => x[1]), out = [
    el('div', {className: 'stats rep'}, stat([t.calls, t.calls], 'calls', b.calls), stat([air(t.ms), t.ms], 'on the air', b.ms), stat([t.radios, t.radios], 'radios', b.radios), el('div', {className: 'stat'}, el('b', {textContent: r.emergencies.length}), el('span', {textContent: 'emergencies'}))),
    card('When it was busy', heat)];
  if (r.emergencies.length) out.push(card('Emergencies', el('ul', {className: 'keys'}, ...r.emergencies.map(c => el('li', {}, el('span', {}, idButton(srcType(c), c.src), ...(c.tgt ? [' to ', idButton(c.to_radio ? 'radio' : 'tg', c.tgt)] : [])), el('small', {textContent: when(c.start) + (c.kind === 'signal' ? ', alarm button' : ', voice')}))))));
  if (flagged.length || r.missed.length) out.push(card('Encryption and unknown radios', el('ul', {className: 'keys'}, ...flagged.map(([f, n]) => el('li', {}, FLAGS[f], el('b', {textContent: n + (n === 1 ? ' call' : ' calls')}))),
    ...r.missed.map(m => el('li', {}, `Not decoded, ${m.name || (m.kid ? 'key ' + hex(m.kid, 4) : 'basic privacy')}`, el('b', {textContent: m.calls + (m.calls === 1 ? ' call' : ' calls')}))))));
  if (r.talkgroups.length) out.push(card('Busiest talkgroups', chart(r.talkgroups, 'tg')));
  if (r.radios.length) out.push(card('Busiest radios', chart(r.radios, 'radio')));
  if (r.card.length) out.push(reportCard(r.card, from, to));
  if (r.new.length) out.push(card('Heard for the first time', el('p', {className: 'newids'}, ...r.new.flatMap(x => [idButton(x.type, x.id), ' ']))));
  $('#rep-title').textContent = `${day(from)} to ${day(dayStart(to, -1))}`; $('#rep-body').replaceChildren(...out); await loadRecaps(from / 1000, to / 1000);
}
function reportCard(rows, from, to) {
  const head = ['Radio', 'Calls', 'On air', 'Average', 'Longest', 'Kerchunks', 'Emergencies', 'Voice errors'], cell = v => el('td', {textContent: v});
  const table = el('table', {className: 'huse'}, el('thead', {}, el('tr', {}, ...head.map(t => el('th', {textContent: t})))), el('tbody', {}, ...rows.map(x => el('tr', {}, el('td', {}, idButton(x.type, x.id)),
    ...[x.calls, air(x.ms), secs(x.ms / x.calls), secs(x.longest), x.kerchunks || 0, x.emergencies || 0, x.errs == null ? '-' : x.errs.toFixed(2)].map(cell)))));
  const box = el('section', {className: 'card rep wide'}, el('h2', {textContent: 'Radio report card'}), el('div', {className: 'keytable'}, table),
    el('p', {className: 'hint', textContent: 'A kerchunk is a transmission under 1.5 seconds. Voice errors are per digital voice frame as this computer received them, lower is better. A radio far above the others may have a weak path to the repeater.'}));
  if (canRecap()) {
    const said = el('p', {className: 'recap', hidden: true}), ask = button('Let Claude comment', async () => { ask.disabled = true; try { said.textContent = (await api('roast', {from: from / 1000, to: to / 1000})).text; said.hidden = false; } finally { ask.disabled = false; } });
    ask.title = 'Sends these figures to Anthropic, for traffic with recaps switched on'; box.append(said, el('div', {className: 'row'}, ask));
  }
  return box;
}
rf.oninput = () => guard(loadReport)(); rf.onsubmit = e => e.preventDefault(); $('#rep-print').onclick = () => { const was = document.documentElement.dataset.theme; document.documentElement.dataset.theme = 'light'; print(); document.documentElement.dataset.theme = was; };

// ---- what to watch for: one section per function, a checkbox per channel, one Save per page
const opt = (v, t) => el('option', {value: v, textContent: t});
const encOptions = v => { const o = [opt('enc', 'Must be encrypted, any key'), ...keys.map(k => opt('kid:' + k.kid, 'Must be encrypted with ' + (k.label || 'key ' + k.kid))), opt('clear', 'Must be clear')]; if (v && !o.some(x => x.value === v)) o.push(opt(v, 'Must be encrypted with key ' + v.slice(4))); return o; };
const voiceOf = c => !['analog', 'am'].includes(c.mode);
// on: the channels it can work on. detail: what a ticked channel still has to say. tg: its name in a talkgroup exception.
const FNS = {
  enc: {on: voiceOf, tg: 'Encryption', detail: (c, v) => { const s = el('select', {ariaLabel: `${c.name}: calls must be`}, ...encOptions(v)); s.value = v || 'enc'; return [s, () => s.value, s]; }, off: ''},
  unknown: {on: c => c.mode !== 'am', tg: 'Flag unknown radios'}, skip: {on: c => c.mode !== 'am', tg: 'Keep IDs off the list'},
  quiet: {on: () => true, detail: (c, v) => { const i = el('input', {type: 'number', min: 0.25, max: 720, step: 0.25, required: true, value: v || 4, ariaLabel: `${c.name}: hours of silence`}); return [el('span', {className: 'hours'}, 'after', i, 'hours'), () => +i.value, i]; }, off: 0},
  clean: {on: c => ['analog', 'am', 'p25a', 'dmra'].includes(c.mode)}, text: {on: () => true, tg: 'Transcripts'}, recap: {on: () => true, tg: 'Recap with Claude'}};
// Watch and Transcripts are two pages over one set of rules. Each one changes only its own fields and leaves the rest of a rule as it is.
function board(sel, {fns, extra, live, done}) {
  const f = $(sel), more = el('button', {type: 'button', textContent: 'Add an exception'}), excs = f.querySelector('.excs') || el('div'); let get = {}, was = '', heard = [], own = [];
  function drawFn(k) {
    const box = f.querySelector(`[data-fn=${k}]`), fn = FNS[k], chans = S.channels.filter(fn.on), all = box.parentElement.querySelector('.all') || el('button', {type: 'button', className: 'all'}), ticks = [];
    box.parentElement.hidden = !own.includes(k) || !chans.length; get[k] = {};
    box.classList.toggle('detail', !!fn.detail);
    box.replaceChildren(...chans.map(c => {
      const v = (S.watch[c.id] || {})[k], t = el('input', {type: 'checkbox', checked: !!v}), [more, val, field] = fn.detail?.(c, v) || []; ticks.push(t);
      const show = () => { if (more) more.hidden = field.disabled = !t.checked; }; t.show = show; t.onchange = show; show();
      get[k][c.id] = () => t.checked ? val ? val() : true : fn.off ?? false;
      return el('div', {}, el('label', {className: 'check'}, t, el('span', {textContent: c.name})), ...(more ? [more] : []));
    }));
    all.hidden = chans.length < 3; box.previousElementSibling.append(all);
    all.sync = () => { all.textContent = ticks.every(t => t.checked) ? 'Untick all' : 'Tick all'; all.ariaLabel = `${all.textContent} channels: ${box.previousElementSibling.querySelector('h3').textContent}`; };
    all.onclick = () => { const on = !ticks.every(t => t.checked); for (const t of ticks) { t.checked = on; t.show(); } changed(); }; all.sync();
  }
  function exception(chan, id, k, v) {
    const chans = S.channels.filter(voiceOf), can = own.filter(x => FNS[x].tg), ids = [...new Set([...heard.map(t => t.id), ...Object.keys(names.tg).map(Number), ...(id ? [+id] : [])])].sort((a, b) => a - b);
    const ch = el('select', {}, ...chans.map(c => opt(c.id, c.name))), pick = el('select', {}, opt('', 'Choose one'), ...ids.map(t => opt(t, names.tg[t] ? `${names.tg[t]} (${t})` : t)), opt('other', 'Another ID')), other = el('input', {inputMode: 'numeric', placeholder: 'Talkgroup ID', ariaLabel: 'Talkgroup ID', hidden: true});
    const what = el('select', {}, ...can.map(x => opt(x, FNS[x].tg))), how = el('select'), rm = el('button', {type: 'button', textContent: 'Remove'});
    const choices = v => { how.replaceChildren(...(what.value === 'enc' ? [...encOptions(v), opt('', "Don't check")] : [opt('1', 'Yes'), opt('0', 'No')])); if (v !== undefined) how.value = typeof v === 'boolean' ? v ? '1' : '0' : v; };
    if (chan) ch.value = chan; pick.value = id || ''; if (k) what.value = k; choices(v);
    pick.onchange = () => { other.hidden = pick.value !== 'other'; if (!other.hidden) other.focus(); }; what.onchange = () => choices();
    const cell = (t, ...e) => el('label', {}, el('span', {textContent: t}), ...e), line = el('div', {className: 'exc'}, ...(chans.length > 1 ? [cell('Channel', ch)] : []), cell('Talkgroup', pick, other), ...(can.length > 1 ? [cell('What', what)] : []), cell(can.length > 1 ? 'Setting' : FNS[can[0]].tg, how), rm);
    line.style.setProperty('--n', line.children.length - 1);
    rm.onclick = () => { line.remove(); changed(); more.focus(); };
    line.value = () => [ch.value, pick.value === 'other' ? other.value.trim() : pick.value, what.value, what.value === 'enc' ? how.value : how.value === '1'];
    return line;
  }
  const lines = () => [...excs.children].map(e => e.value());
  const state = () => JSON.stringify([own.map(k => Object.entries(get[k]).map(([i, g]) => [i, g()])), lines(), ...[...f.elements].filter(e => e.name).map(e => e.value)]);
  function changed() {
    f.dirty = state() !== was; f.querySelector('.unsaved').textContent = f.dirty ? 'Not saved yet' : ''; f.querySelector('.undo').hidden = !f.dirty; f.querySelector('.err').textContent = '';
    f.querySelectorAll('.all').forEach(a => a.sync()); live?.(f, k => Object.values(get[k] || {}).some(g => g()) || lines().some(([, , w, v]) => w === k && v));
  }
  async function draw(force) {
    if (f.dirty && !force) return; // what someone is still editing stays put
    heard = await api('talkgroups'); if (f.dirty && !force) return;
    own = fns(); get = {}; for (const k of f.querySelectorAll('[data-fn]')) drawFn(k.dataset.fn);
    f.querySelector('.nochan').hidden = S.channels.some(c => own.some(k => FNS[k].on(c))); const diff = f.querySelector('.diff'); if (diff) diff.hidden = !S.channels.some(voiceOf);
    excs.replaceChildren(...S.channels.filter(voiceOf).flatMap(c => Object.entries(S.watch[c.id]?.tgs || {}).flatMap(([id, r]) => own.filter(k => k in r && FNS[k].tg).map(k => exception(c.id, id, k, r[k])))));
    extra.fill(f); was = state(); changed();
  }
  if (excs.parentElement) excs.after(more); more.onclick = () => { const e = exception(); excs.append(e); e.querySelector('select').focus(); changed(); };
  f.addEventListener('input', changed); f.addEventListener('change', changed); f.querySelector('.undo').onclick = guard(() => draw(true));
  onForm(sel, async () => {
    const rules = {}, seen = new Set();
    for (const c of S.channels) {
      const old = S.watch[c.id] || {}, r = {...old, tgs: {}};
      for (const k of own) if (get[k][c.id]) r[k] = get[k][c.id]();
      for (const [i, t] of Object.entries(old.tgs || {})) { const rest = Object.fromEntries(Object.entries(t).filter(([k]) => !voiceOf(c) || !own.includes(k))); if (Object.keys(rest).length) r.tgs[i] = rest; }
      rules[c.id] = r;
    }
    for (const [c, id, k, v] of lines()) {
      if (!id) throw new Error('Choose a talkgroup for every exception, or remove the row.');
      if (seen.has(c + ' ' + +id + k)) throw new Error(`Talkgroup ${id} has two exceptions for "${FNS[k].tg}". Remove one.`);
      seen.add(c + ' ' + +id + k); if (rules[c]) rules[c].tgs[id] = {...rules[c].tgs[id], [k]: v};
    }
    S = await api('watch', {rules, ...extra.read(f)}); toast(done); await init(); await draw(true); await refreshSettings();
  });
  return draw;
}
const drawWatch = board('#f-watch', {fns: () => ['enc', 'unknown', 'skip', 'quiet'], done: 'Watch settings saved',
  extra: {fill: f => { f.keywords.value = S.keywords.join('\n'); }, read: f => ({keywords: f.keywords.value.split(/[\n,]+/)})}});
const drawNoiseForm = board('#f-noise', {fns: () => ['clean'], done: 'Noise cleanup saved', extra: {fill: () => {}, read: () => ({})}});
const drawNoise = async () => { await drawNoiseForm(); noiseNow(last.noise); };
function noiseNow(n) {
  const p = $('#noise-now'); p.hidden = n.step === 'off'; const left = n.waiting && n.left > 90 ? `, about ${Math.round(n.left / 60)} minutes of work` : '';
  p.className = n.step === 'error' ? 'err' : 'hint';
  p.textContent = n.step === 'error' ? n.error : n.step === 'download' ? 'Downloading the filter' + (n.count ? `, ${Math.round(n.count[0] / n.count[1] * 100)}%` : '') + '. This happens once.'
    : (n.waiting ? `${n.waiting} recording${n.waiting > 1 ? 's' : ''} waiting${left}.` : 'Up to date.') + (n.speed ? ` This computer needs ${n.speed < .1 ? 'less than 0.1' : 'about ' + n.speed.toFixed(1)} seconds for each second of audio.` : '') + (n.speed > .9 ? ' That is too slow to keep up with a busy channel.' : '');
}
setInterval(guard(async () => { if (!document.hidden && !$('#app').hidden && page === 'settings' && showing() === 'noise' && me.admin) noiseNow(last.noise = await api('noise')); }), 4000);
const wordsOn = () => last.alerts.some(p => p.on && p.tone_words && !p.short); // the words after a tone-out need the speech model too
const textPicked = () => Object.values(S.watch || {}).some(w => [w, ...Object.values(w.tgs || {})].some(r => r.text || r.recap && last.claude.on)), textOn = () => textPicked() || wordsOn();
const drawTextForm = board('#f-texts', {fns: () => last.claude.on ? ['text', 'recap'] : ['text'], done: 'Transcript settings saved',
  extra: {fill: f => fill(f, S), read},
  live: (f, any) => { const on = any('text') || any('recap') || wordsOn(); f.querySelectorAll('.later').forEach(e => e.hidden = !on); $('#text-off').hidden = on || !S.channels.length; }});
const drawTexts = async () => { for (const e of ['#tq-settings', '#helper']) $(e).hidden = !textOn(); $('#earlier').hidden = !textPicked(); if (textPicked()) countBack().catch(() => {}); await drawTextForm(); };

// ---- recordings from before transcripts were on
const backHours = () => Math.round(+$('#back-n').value * +$('#back-unit').value);
async function countBack() {
  const p = $('#back-now'), nums = $('#back-stats'), go = $('#earlier button'), h = backHours(), ask = countBack.last = {}; go.disabled = true;
  if (!(h >= 1 && $('#back-n').checkValidity())) { nums.hidden = true; return p.textContent = 'Enter a whole number, 1 or more.'; }
  const r = await api('transcribe/earlier?hours=' + h); if (ask !== countBack.last) return;
  go.disabled = !r.calls; nums.hidden = !r.calls; countBack.open = r.calls && r.work == null && !r.slow;
  nums.replaceChildren(...[[r.calls, r.calls === 1 ? 'recording without a transcript' : 'recordings without a transcript'], [span_(r.audio), 'of audio'], [r.work != null ? '~' + span_(Math.max(1, r.work)) : r.slow ? 'Not soon' : '?', 'to write them']].map(([v, t]) => el('div', {className: 'stat'}, el('b', {textContent: v}), el('span', {textContent: t}))));
  p.textContent = r.calls ? r.slow ? 'New calls already keep this computer busy, so it would not get to these. Choose a faster model first.' : r.work == null ? 'The time shows as soon as ConvWatch knows how fast transcripts are written here.' : 'An estimate, from how fast transcripts are written here and how busy the last hour was.' : 'Every recording from that time has a transcript or is waiting for one.';
}
$('#earlier').oninput = () => { $('#earlier button').disabled = true; clearTimeout(countBack.t); countBack.t = setTimeout(guard(countBack), 300); };
$('#earlier').onsubmit = guard(async e => { e.preventDefault(); const r = await api('transcribe/earlier', {hours: backHours()}); toast(`${r.calls} recording${r.calls === 1 ? '' : 's'} added to the queue`); await countBack(); await loadQueue(); });

// ---- paging tones: every pair that was named, entered or heard, and who hears about it
const hz = t => t.split('/').join(' then ') + ' Hz', listens = (p, t) => p.events.includes('tone') && (p.tones ? p.tones.includes(t?.key) : !!t?.name || !p.named_tones), usualFor = t => last.alerts.filter(p => p.on && listens(p, t));
async function drawTones() {
  const {pairs, on} = await api('tones'), mine = pairs.filter(t => t.name || t.saved), rest = pairs.filter(t => !t.name && !t.saved);
  const goes = t => { const to = t.to ? last.alerts.filter(p => t.to.includes(p.id)) : usualFor(t), names_ = to.map(p => p.name + (p.on ? '' : ' (turned off)')).join(', '); return names_ ? 'Alerts go to ' + names_ : t.to ? 'No alerts, on purpose' : 'No alerts yet. No destination listens for it'; };
  const heard = t => t.heard ? `Heard ${t.heard} ${t.heard === 1 ? 'time' : 'times'}, last ${when(t.last)}` + (S.channels.length > 1 && t.chan ? ' on ' + chanName(t.chan) : '') : 'Not heard yet';
  $('#tone-where').replaceChildren(...(on.length ? [`Listening on ${on.join(', ')}. `] : ['No analog or P25 channel is turned on, so nothing can be heard yet. Add one under ', el('a', {href: '#settings/channels', textContent: 'Channels'}), '. ']), ...(last.alerts.length ? [] : ['To get messages, first add a destination under ', el('a', {href: '#settings/alerts', textContent: 'Alerts'}), '.']));
  $('#tone-list').replaceChildren(...mine.map(t => item(t.name || hz(t.tone), [t.name ? `${hz(t.tone)}. ${heard(t)}` : heard(t), goes(t)], t.to && !t.to.length ? 'off' : '', button('Edit', () => editTone(t))))); $('#tone-none').hidden = mine.length > 0;
  $('#tone-new').hidden = !rest.length; const row = t => item(hz(t.tone), heard(t), '', button('Name it', () => editTone(t)));
  $('#tone-heard').replaceChildren(...rest.slice(0, 12).map(row), ...(rest.length > 12 ? [el('details', {}, el('summary', {textContent: `${rest.length - 12} more`}), el('div', {className: 'items'}, ...rest.slice(12, 200).map(row)))] : []));
}
function editTone(t) {
  const f = openDialog('#tone-dialog', !t ? 'Add a tone pair' : t.name || t.saved ? 'Edit ' + (t.name || hz(t.tone)) : 'Name this pair', async f => {
    const who = f.elements.who.value, to = who === 'usual' ? null : who === 'none' ? [] : [...f.querySelectorAll('.dests :checked')].map(i => i.value);
    if (who === 'only' && !to.length) throw new Error('Pick at least one destination, or choose Nobody.');
    await api('tones', {key: t?.key ?? null, a: f.elements.a.value.trim(), b: f.elements.b.value.trim(), name: f.elements.name.value, to}); toast('Tone pair saved'); drawTones.soon = true;
  }, t && (t.name || t.saved) ? async () => { if (!confirm(`Remove ${t.name || hz(t.tone)}?` + (t.heard ? ' It was heard on the air, so it stays in the list of pairs without a name.' : ''))) return false; await api('tones/remove', {key: t.key}); } : null);
  const [a, b] = (t?.tone || '').split('/'); f.elements.name.value = t?.name || ''; f.elements.a.value = a || ''; f.elements.b.value = b || ''; f.elements.a.readOnly = f.elements.b.readOnly = !!t?.heard && !t.rough; $('#tone-rough').hidden = !t?.rough;
  f.elements.who.value = !t?.to ? 'usual' : t.to.length ? 'only' : 'none'; f.querySelector('[value=only]').disabled = !last.alerts.length;
  f.querySelector('.dests').replaceChildren(...last.alerts.map(p => el('label', {className: 'check'}, el('input', {type: 'checkbox', value: p.id, checked: !!t?.to?.includes(p.id)}), ' ' + p.name + (p.on ? '' : ' (turned off)'))));
  const shape = () => {
    const who = f.elements.who.value, to = usualFor({key: t?.key, name: f.elements.name.value.trim()}).map(p => p.name).join(', '); f.querySelector('.picks_').hidden = who !== 'only';
    $('#tone-usual').replaceChildren(...(!last.alerts.length ? ['There is no destination yet. Add one under ', el('a', {href: '#settings/alerts', textContent: 'Alerts', onclick: () => $('#tone-dialog').close()}), ', then come back.'] : who === 'usual' ? [to ? `Right now that is ${to}.` : 'Right now no destination listens for it, so nobody is told.'] : who === 'only' ? ['They get it whatever is chosen for them under Alerts. Their days and hours still count.'] : []));
  };
  f.onchange = shape; f.elements.name.oninput = shape; shape();
}
$('#addtone').onclick = () => editTone(); $('#tone-dialog').addEventListener('close', () => { if (page === 'settings' && showing() === 'tones') setTimeout(guard(drawTones), 300); });

// ---- where the transcripts stand: what is being written, what waits, and how far behind that is
const mb = n => (n / 1e6).toFixed(0), span_ = s => s < 90 ? Math.round(s) + ' s' : s < 5400 ? Math.round(s / 60) + ' min' : s < 172800 ? (s / 3600).toFixed(s < 36000 ? 1 : 0) + ' h' : Math.round(s / 86400) + ' days';
const MODEL = {tiny: 'Fast', base: 'Balanced', small: 'Best'};
function queueHead(s) {
  const wait = s.waiting, late = s.oldest ? Date.now() / 1000 - s.oldest : 0;
  if (s.step === 'error') return ['bad', wait ? `Stopped, ${wait} waiting` : 'Stopped'];
  if (s.step === 'download') return ['busy', s.what === 'engine' ? 'Downloading the speech engine' : `Downloading the speech model, ${Math.floor(s.count[0] / s.count[1] * 100)}%`];
  if (!s.wanted && !wait) return ['off', 'Transcripts are off'];
  if (s.step === 'helper' && s.helper && !s.helper.online && wait) return ['bad', `The other computer is offline, ${wait} waiting`];
  return wait ? ['busy', `${wait} waiting` + (late ? `, ${span_(late)} behind` : '')] : ['ok', 'Up to date'];
}
const writer = s => s.step === 'helper' && s.helper && s.helper.name || 'This computer';
function drawQueue(box, s, full) {
  const [tone, head] = queueHead(s), stat = (v, t) => el('div', {className: 'stat'}, el('b', {textContent: v}), el('span', {textContent: t})), out = [];
  if (full) out.push(el('h2', {textContent: 'Transcripts right now'}), el('p', {className: 'tqhead ' + tone}, el('i'), head));
  if (s.step === 'error') out.push(el('p', {className: 'err', textContent: s.error + (s.retry ? ` It tries again in ${span_(s.retry)}.` : '')}));
  if (s.step === 'download' && s.count) {
    const [a, b] = s.count, bar = el('div', {className: 'big-meter'}, el('i')); bar.firstChild.style.width = a / b * 100 + '%'; bar.setAttribute('role', 'progressbar'); bar.setAttribute('aria-valuenow', Math.round(a / b * 100));
    out.push(bar, el('p', {className: 'hint', textContent: `${mb(a)} of ${mb(b)} MB` + (s.rate ? `, ${s.rate > 1e6 ? (s.rate / 1e6).toFixed(1) + ' MB' : Math.round(s.rate / 1e3) + ' KB'} a second, about ${span_((b - a) / s.rate)} left` : '') + '. It picks up where it stopped if the connection drops.'}));
  }
  if (s.wanted || s.waiting || s.day) {
    out.push(el('div', {className: 'stats'}, stat(s.waiting, 'waiting' + (s.audio ? `, ${span_(s.audio)} of audio` : '')), stat(s.oldest ? span_(Date.now() / 1000 - s.oldest) : 'None', 'behind, oldest waiting'), stat(!s.waiting ? 'Now' : s.left != null ? '~' + span_(s.left) : s.load ? 'Not soon' : '?', 'until caught up'), stat(s.hour, 'written in the last hour'), stat(s.day, 'in the last 24 hours')));
    if (s.earlier) out.push(el('p', {className: 'hint', textContent: `${s.earlier === s.waiting ? 'These are' : s.earlier + ' of these are'} earlier recordings you asked for. New calls go first.`}));
    if (s.speed) out.push(el('p', {className: 'hint', textContent: s.speed <= 1 ? `${writer(s)} writes ${(1 / s.speed).toFixed(1)} times as fast as people talk.` : `${writer(s)} needs ${s.speed.toFixed(1)} seconds for each second of audio.`}));
    if (s.load >= .95) out.push(el('p', {className: 'err', textContent: 'Calls come in faster than this computer can write them. Choose a faster model, or turn on transcripts for fewer talkgroups. New calls that wait longer than two days are dropped.'}));
  }
  const who = c => (c.src ? label(srcType(c), c.src) : 'No ID') + (c.tgt ? ', ' + label(c.to_radio ? 'radio' : 'tg', c.tgt) : ''), line = (c, t, cls) => { const b = el('button', {type: 'button', className: 'tqrow ' + (cls || '')}, el('time', {textContent: when(c.start)}), el('b', {textContent: who(c)}), el('span', {textContent: secs(c.ms)}), el('small', {textContent: t})); b.title = 'Play'; b.onclick = guard(() => play(c)); return b; };
  const list = (t, rows) => rows.length ? [el('div', {className: 'tqlist'}, el('h3', {textContent: t}), ...rows)] : [];
  const shown = s.queue.slice(0, full ? 12 : 6), more = s.waiting - shown.length - (s.now ? 1 : 0);
  out.push(...list('Writing now', s.now ? [line(s.now, span_(s.now.for) + ' so far', 'live')] : []), ...list('Next, newest first', [...shown.map((c, i) => line(c, `Number ${i + 1}`)), ...(shown.length && more > 0 ? [el('p', {className: 'hint', textContent: `and ${more} more`})] : [])]),
    ...list('Just finished', s.recent.map(c => line(c, `${c.words ? c.words + ' words' : 'no speech found'}, took ${c.took} s` + (c.after < 86400 ? `, ready ${span_(c.after)} after the call` : '')))));
  if (full && me.admin) {
    const again = el('button', {type: 'button', textContent: 'Try again now'}), skip = el('button', {type: 'button', textContent: 'Clear the queue'});
    again.onclick = guard(async () => { await api('transcribe/retry', {}); setTimeout(guard(loadQueue), 600); }); skip.onclick = guard(async () => { if (!confirm(`Skip the ${s.waiting} waiting recordings? They stay, and you can still transcribe one from the player.`)) return; await api('transcribe/skip', {}); await loadQueue(); });
    out.push(el('p', {className: 'hint', textContent: s.step === 'helper' ? `${writer(s)} is writing them, with the speech model set on that computer.` : `Speech model: ${MODEL[s.model]}, ${mb(s.bytes)} MB, ${s.installed ? 'installed' : s.step === 'download' ? 'on its way' : 'not downloaded yet'}.`}));
    if (s.step === 'error' || s.waiting) out.push(el('div', {className: 'row'}, ...(s.step === 'error' ? [again] : []), ...(s.waiting ? [skip] : [])));
  }
  box.replaceChildren(...out);
}
async function loadQueue() {
  const set = page === 'settings' && showing() === 'transcripts', pb = page === 'playback'; if (!set && !pb || !may('recordings')) return;
  const s = await api('transcripts');
  if (s.helper && me.admin) drawHelper(s.helper);
  if (set && textOn()) drawQueue($('#tq-settings'), s, true);
  if (set && countBack.open && !$('#earlier').hidden) countBack().catch(() => {}); // its speed may be known by now
  if (pb) { const d = $('#tq-play'), [tone, head] = queueHead(s); d.hidden = !s.wanted && !s.waiting && s.step !== 'download'; d.firstElementChild.replaceChildren(el('span', {className: 'tqhead ' + tone}, el('i'), 'Transcripts: ' + head[0].toLowerCase() + head.slice(1))); if (d.open) drawQueue(d.lastElementChild, s); }
}
loadQueue.soon = () => { loadQueue.t ||= setTimeout(() => { loadQueue.t = 0; loadQueue().catch(() => {}); }, 400); };
$('#tq-play').ontoggle = () => loadQueue.soon(); setInterval(() => { if (!document.hidden && $('#app') && !$('#app').hidden) loadQueue.soon(); }, 5000);

// ---- alerts
const HOW = {
  discord: ['In Discord, open the channel settings, then Integrations, then Webhooks.', 'Make a new webhook and copy its URL.'],
  slack: ['Open api.slack.com/apps and create an app from scratch in your workspace.', 'Turn on Incoming Webhooks and add one for the channel you want.', 'Copy the webhook URL.'],
  teams: ['In the Teams channel, open the menu and choose Workflows.', 'Pick the template that posts to a channel when a webhook request is received.', 'Copy the URL it shows at the end.'],
  gchat: ['Open the space, then its menu, then Apps & integrations.', 'Add a webhook and copy its URL. This needs a Google Workspace account.'],
  telegram: ['In Telegram, write to @BotFather, send /newbot and follow the steps. Paste the token here.', 'Write anything to your new bot, or add it to a group and write there.', 'Select Find my chat.'],
  ntfy: ['Install the ntfy app and subscribe to the topic below.', 'Anyone who knows the topic can read it, so keep it hard to guess. Or use your own server.'],
  pushover: ['Install Pushover and copy your user key from its home page.', 'Create an application there and copy its token.'],
  webhook: ['ConvWatch sends JSON with event, title, text, time, channel, radio and talkgroup.', 'Works with Home Assistant, Node-RED, n8n and similar.'],
  m365: ['Open entra.microsoft.com, then App registrations, then New registration. Name it ConvWatch, leave the rest and register.', 'Copy the Application (client) ID and Directory (tenant) ID from its Overview page into the boxes below.', 'Open Authentication and turn on "Allow public client flows".', 'Save here, then sign in as the account that should send the mail. ConvWatch can send as it, but cannot read its mail.'],
  google: ['Open console.cloud.google.com, make a project named ConvWatch, and turn on the Gmail API.', 'Under Google Auth Platform, set the app up with audience Internal, so only your organization can use it and the sign-in does not run out.', 'Under Clients, create one of type Desktop app and copy its ID and secret into the boxes below.', 'Save here, then sign in as the account that should send the mail. ConvWatch can send as it, but cannot read its mail.']};
function drawAlerts(d) {
  $('#alert-list').replaceChildren(...d.alerts.map(p => {
    const mail = p.kind === 'm365' || p.kind === 'google', st = p.status, chans = p.chans ? p.chans.map(chanName).join(', ') || 'no channels' : '';
    const need = mail && !p.signed_in, now = need ? 'Not signed in yet' : st.error ? 'Last try failed: ' + st.error : st.ok ? 'Last sent ' + when(st.ok) : mail ? 'Sends as ' + p.account : '';
    const btns = [...(mail ? [button(p.signed_in ? 'Sign in again' : 'Sign in', () => mailSignIn(p))] : []), ...(need ? [] : [button('Test', async () => { try { await api('alerts/test', {id: p.id}); toast('Sent. Check that it arrived.'); } finally { await init(); } })]), button('Edit', guard(() => editAlert(p)))];
    const times = (p.from != null ? `. From ${p.from}:00 until ${p.to}:00` : '') + (p.days ? `. ${p.days.length} days a week` : '');
    return item(p.name, [p.events.map(e => d.alert_events[e]).join(', ') + (chans ? '. Only ' + chans : '') + times, p.on ? now : 'Turned off'], p.on ? '' : 'off', ...btns);
  }));
  $('#alert-none').hidden = d.alerts.length > 0; const weekly = d.alerts.some(p => p.on && p.events.includes('report')); $('#f-report .when').hidden = !weekly; $('#report-off').hidden = weekly; if (!drawAlerts.done) { fill($('#f-report'), S); fill($('#f-remind'), S); drawAlerts.done = true; }
}
async function editAlert(p) {
  const {pairs} = await api('tones');
  let kind = p?.kind || 'discord', made;
  const f = openDialog('#alert-dialog', p ? 'Edit ' + p.name : 'Add a destination', async f => {
    const o = {id: p?.id || '', kind, name: f.elements.name.value, on: !p || f.elements.on.checked, short: f.elements.short.checked, events: [...f.querySelectorAll('.events :checked')].map(i => i.value), named_tones: f.elements.which.value === 'named', tones: f.elements.which.value === 'picked' ? [...f.querySelectorAll('.tonepicks :checked')].map(i => +i.value) : null, tone_words: f.elements.tone_words.checked, days: [...f.querySelectorAll('.days :checked')].map(i => +i.value), from: f.elements.from.value, to: f.elements.to.value, chans: f.elements.allchans.checked ? null : [...f.querySelectorAll('.achans :checked')].map(i => +i.value)};
    for (const i of f.querySelectorAll('.fields [name]')) o[i.name] = i.value;
    made = (await api('alerts', o)).id; toast('Saved');
    if (kind === 'm365' || kind === 'google') setTimeout(() => { const n = last.alerts.find(x => x.id === made); if (n && !n.signed_in) mailSignIn(n); }, 400);
  }, p ? async () => { if (!confirm(`Remove ${p.name}?`)) return false; await api('alerts/remove', {id: p.id}); } : null);
  const pick = f.elements.kind, tick = (value, text, on) => el('label', {className: 'check'}, el('input', {type: 'checkbox', value, checked: on}), ' ' + text);
  pick.replaceChildren(...Object.entries(last.alert_kinds).map(([k, v]) => opt(k, v[0]))); pick.value = kind; pick.parentElement.hidden = !!p;
  f.elements.name.value = p?.name || ''; f.elements.short.checked = !!p?.short; f.elements.on.checked = !p || p.on; f.elements.on.parentElement.hidden = !p;
  f.querySelector('.events').replaceChildren(...Object.entries(last.alert_events).map(([k, t]) => tick(k, t, p ? p.events.includes(k) : !['unknown', 'command', 'recap', 'keyword'].includes(k))));
  const tones = () => f.querySelector('.tonesopt').hidden = !f.querySelector('.events [value=tone]').checked; f.querySelector('.events').onchange = tones; tones();
  f.elements.which.value = p?.tones ? 'picked' : p?.named_tones ? 'named' : 'all'; f.elements.tone_words.checked = p ? !!p.tone_words : true;
  // A pair that was given destinations of its own on the Paging tones page goes to those, so the ticks show what really happens.
  const gets = t => t.to ? !!p && t.to.includes(p.id) : !!p?.tones?.includes(t.key), listed = pairs.filter(t => t.name || t.saved || gets(t)), others = pairs.filter(t => !listed.includes(t)).slice(0, 30);
  const pairTick = t => tick(t.key, t.name ? `${t.name} (${hz(t.tone)})` : hz(t.tone), gets(t));
  f.querySelector('.tonepicks').replaceChildren(...listed.map(pairTick), ...(others.length ? [el('details', {open: !listed.length}, el('summary', {textContent: 'Heard, not named yet'}), ...others.map(pairTick))] : []));
  const whichTones = () => {
    const w = f.elements.which.value, apart = pairs.filter(t => t.to && !(p && t.to.includes(p.id))).map(t => t.name || hz(t.tone)); f.querySelector('.tonepicks').hidden = w !== 'picked' || !pairs.length;
    f.querySelector('.tonenote').replaceChildren(...(w === 'picked' ? pairs.length ? [] : ['No tones are in the list yet. They show up when they are heard, or add them under ', el('a', {href: '#settings/tones', textContent: 'Paging tones', onclick: () => $('#alert-dialog').close()}), '.'] : apart.length ? [`Not ${apart.join(', ')}: ${apart.length > 1 ? 'those have' : 'that one has'} destinations of ${apart.length > 1 ? 'their' : 'its'} own.`] : [])); f.querySelector('.tonenote').hidden = !f.querySelector('.tonenote').childNodes.length;
  };
  for (const i of f.elements.which) i.onchange = whichTones; whichTones();
  f.querySelector('.days').replaceChildren(...'Monday Tuesday Wednesday Thursday Friday Saturday Sunday'.split(' ').map((t, i) => tick(i, t, !p?.days || p.days.includes(i))));
  for (const s of f.querySelectorAll('.hours')) { s.replaceChildren(opt('', 'Any time'), ...Array.from({length: 24}, (_, h) => opt(h, String(h).padStart(2, '0') + ':00'))); s.value = p?.[s.name] ?? ''; }
  f.elements.allchans.checked = !p || p.chans === null; f.elements.allchans.onchange = () => f.querySelector('.achans').hidden = f.elements.allchans.checked; f.elements.allchans.onchange();
  f.querySelector('.achans').replaceChildren(...S.channels.map(c => tick(c.id, c.name, !!p?.chans?.includes(c.id)))); f.querySelector('.scope').hidden = S.channels.length < 2;
  function shape() {
    kind = pick.value; f.elements.name.placeholder = last.alert_kinds[kind][0];
    f.querySelector('.how').replaceChildren(...HOW[kind].map(t => el('li', {textContent: t})));
    f.querySelector('.fields').replaceChildren(...last.alert_kinds[kind][1].map(([n, text, hide]) => {
      const i = el('input', {name: n, autocomplete: 'off', spellcheck: false, value: p ? [p[n]].flat().join(', ') : ''}); i.autocapitalize = 'none';
      if (p?.stored.includes(n)) i.placeholder = 'Saved. Leave blank to keep it.';
      if (n === 'topic' && !p) i.value = 'convwatch-' + b64(crypto.getRandomValues(new Uint8Array(9))).replace(/[-_]/g, 'x'); if (n === 'server' && !p) i.value = 'https://ntfy.sh'; if (n === 'to') i.placeholder = 'chief@example.com, captain@example.com';
      const l = el('label', {}, text + (kind === 'ntfy' && n === 'token' ? ' (only if your server needs one)' : ''), i);
      if (n === 'chat') { const b = el('button', {type: 'button', textContent: 'Find my chat'}), err = f.querySelector('.err'); b.onclick = async () => { err.textContent = ''; try { const got = await api('alerts/telegram', {id: p?.id, token: f.querySelector('.fields [name=token]').value}); if (!got.length) throw new Error('No messages to the bot yet. Write something to it, then try again.'); const s = el('select', {}, ...got.map(c => opt(c.id, c.name))); s.onchange = () => i.value = s.value; i.value = got[0].id; b.replaceWith(s); } catch (x) { err.textContent = x.message; } }; l.append(b); }
      return l;
    }));
  }
  pick.onchange = shape; shape();
}
$('#addalert').onclick = guard(() => editAlert());
function mailSignIn(p) {
  const d = $('#mail-dialog'), body = d.querySelector('.body'), err = d.querySelector('.err'), who = p.kind === 'm365' ? 'Microsoft' : 'Google'; let live = true, timer;
  d.querySelector('h2').textContent = 'Sign in to ' + who; d.querySelector('.cancel').onclick = () => d.close(); d.onclose = () => { live = false; clearTimeout(timer); };
  const finish = async () => { d.close(); await init(); toast('Signed in. Send a test to be sure.'); }, link = (u, t) => el('a', {className: 'btn primary', href: u, target: '_blank', rel: 'noopener', textContent: t});
  async function begin(code) {
    err.textContent = ''; body.replaceChildren(el('p', {className: 'hint', textContent: 'Starting.'})); clearTimeout(timer);
    let r; try { r = await api('alerts/signin', {id: p.id, code}); } catch (x) { body.replaceChildren(); err.textContent = x.message; return; }
    if (r.code) {
      const other = el('button', {type: 'button', textContent: 'My company blocks these codes'}); other.onclick = () => begin(false);
      body.replaceChildren(el('p', {textContent: 'Open the Microsoft page and enter this code:'}), el('div', {className: 'sticker', textContent: r.code}), link(r.url, 'Open Microsoft'), el('p', {className: 'waiting', textContent: 'Waiting for you to sign in there. This window notices by itself.'}), other);
      const ask = async () => { if (!live) return; try { if ((await api('alerts/finish', {id: p.id})).done) return finish(); } catch (x) { if (live) err.textContent = x.message; return; } timer = setTimeout(ask, r.every * 1000); }; timer = setTimeout(ask, r.every * 1000);
    } else {
      const i = el('input', {placeholder: 'http://', autocomplete: 'off', spellcheck: false}), go = el('button', {type: 'button', className: 'primary', textContent: 'Finish'});
      go.onclick = async () => { err.textContent = ''; go.disabled = true; try { await api('alerts/finish', {id: p.id, address: i.value}); await finish(); } catch (x) { err.textContent = x.message; } go.disabled = false; };
      body.replaceChildren(...(p.kind === 'm365' ? [el('p', {className: 'hint', textContent: 'First add http://localhost in the app registration, under Authentication, as a "Mobile and desktop applications" address.'})] : []), el('p', {textContent: `Sign in at ${who} and allow sending mail.`}), link(r.url, 'Open ' + who),
        el('p', {textContent: 'It ends on a page that does not load. That is expected. Copy the whole address of that page and paste it here:'}), el('label', {}, 'Address of that page', i), go);
    }
  }
  begin(p.kind === 'm365'); d.showModal();
}
const mqttShape = onSwitch($('#f-mqtt'), () => last.mqtt.on, async () => { drawMqtt(last.mqtt = await api('mqtt', {on: false})); toast('MQTT is off. Its settings are kept.'); });
function drawMqtt(m) {
  const f = $('#f-mqtt'); if (!drawMqtt.done) { fill(f, {...m, password: ''}); mqttShape(); drawMqtt.done = true; }
  f.password.placeholder = m.stored ? 'Saved. Leave blank to keep it.' : '';
  $('#mq-state').textContent = !m.on ? 'Off. Nothing is published.' + (m.host ? ' Your settings are kept.' : '') : m.ok ? 'Connected.' : m.error || 'Connecting.'; $('#mq-state').classList.toggle('err', m.on && !m.ok && !!m.error);
}
onForm('#f-mqtt', async f => { drawMqtt(last.mqtt = await api('mqtt', read(f))); f.password.value = ''; toast('MQTT settings saved'); setTimeout(guard(init), 2500); });
function drawHelper(h) {
  const t = $('#hp-state'); t.className = h.paired && h.name && !h.online ? 'err' : 'hint';
  t.textContent = !h.paired ? 'Not set up. This computer writes the transcripts.' : h.online ? `${h.name} is connected and writing the transcripts.` : h.name ? `${h.name} was last heard from ${span_(h.ago)} ago.` : 'Waiting for the other computer to connect.';
  $('#hp-fallback').checked = h.fallback; $('#hp-fallbackl').hidden = $('#hp-forget').hidden = !h.paired; $('#hp-pair').textContent = h.paired ? 'New pairing code' : 'Get a pairing code';
  if (h.online) $('#hp-new').hidden = true;
}
$('#hp-pair').onclick = guard(async () => { if ($('#hp-pair').textContent.startsWith('New') && !confirm('The computer that is paired now stops working until you give it the new code.')) return; const r = await api('helper/pair', {}); drawHelper({paired: true, fallback: $('#hp-fallback').checked}); $('#hp-code').value = r.code; $('#hp-new').hidden = false; });
$('#hp-copy').onclick = guard(async () => { await navigator.clipboard.writeText($('#hp-code').value); toast('Copied'); });
$('#hp-forget').onclick = guard(async () => { if (!confirm('Disconnect the other computer? This one writes the transcripts again.')) return; drawHelper(await api('helper/forget', {})); $('#hp-new').hidden = true; });
$('#hp-fallback').onchange = guard(async () => drawHelper(await api('helper/set', {fallback: $('#hp-fallback').checked})));
// What needs someone, on top of every page. Administrators get the way to solve it, everyone else learns why a recording does not play.
function drawNeeds(d) {
  const away = d.public, list = d.needs || (d.locked ? [{title: 'Recordings of encrypted calls are locked', text: 'Encrypted calls are not heard or recorded either, until an administrator unlocks them.'}] : []), act = list.some(x => x.page === 'keys');
  $('#needs').hidden = !list.length;
  $('#needs').replaceChildren(...list.map(x => { const b = x.button && !(away && x.page === 'keys') && el('button', {type: 'button', className: x.page === 'keys' ? 'primary' : '', textContent: x.button}); if (b) b.onclick = () => { location.hash = 'settings/' + x.page; if (x.what === 'locked') setTimeout(() => $('#unlock-phrase').focus(), 300); };
    return el('div', {}, el('p', {}, el('b', {textContent: x.title}), el('span', {textContent: x.text + (away && x.page === 'keys' ? ' This does not work over remote access, only on your own network.' : '')})), ...(b ? [b] : [])); }));
  document.querySelectorAll('header nav a[href="#settings"], .cats a[href="#settings/keys"]').forEach(a => a.classList.toggle('due', act)); setTitle.due = act; setTitle();
}
function drawExtras(d) { drawAlerts(d); drawHelper(d.helper); drawClaude(d.claude); drawMqtt(d.mqtt); }
onForm('#f-remind', f => saveSettings(f, 'Reminders saved'));
onForm('#f-report', f => saveSettings(f, 'Weekly summary saved'));

// ---- recaps by Claude
const canRecap = () => me.recaps && may('recaps');
// The same rule the server applies. Only administrators know the rules here, others get told by the server.
const recapOk = c => { const w = S.watch; if (!me.admin || !w) return true; const r = w[c.chan] || {}, t = !c.to_radio && r.tgs?.[c.tgt] || {}; return !!(t.recap ?? r.recap); };
const recapCard = r => el('article', {className: 'recap'}, el('b', {textContent: r.title}), el('p', {textContent: r.text}), el('small', {textContent: 'Written by Claude from computer transcripts'}));
async function loadRecaps(from, to) {
  const box = $('#rep-recaps'); if (!may('recordings')) return box.replaceChildren();
  const rows = await api(`recaps?from=${Math.floor(from)}&to=${Math.floor(to)}`), KIND = {daily: 'Whole day', incident: 'Incident'};
  box.replaceChildren(...(rows.length ? [el('section', {className: 'card rep'}, el('h2', {textContent: 'Recaps by Claude'}), el('p', {className: 'hint', textContent: 'Written by a computer from computer transcripts. The recordings are what counts.'}), ...rows.map(recapBox))] : []));
  function recapBox(r) { return el('article', {className: 'recap'}, el('b', {textContent: r.title}), el('p', {textContent: r.text}), el('small', {textContent: [KIND[r.kind] || (r.tgt ? label('tg', r.tgt) : r.chan ? chanName(r.chan) : 'Selected calls'), `${when(r.start)} to ${when(r.end)}`, `${r.ids.length} transmissions`].join(', ')})); }
}
const askRecap = async (body, b) => { b.disabled = true; const was = b.textContent; b.textContent = 'Claude is reading'; try { return await api('recap', body); } finally { b.disabled = false; b.textContent = was; } };
const fc = $('#f-claude'), claudeShape = onSwitch(fc, () => last.claude.on, async () => { const c = await api('claude', {on: false}); await init(); drawClaude(c); toast('Claude recaps are off. The key and settings are kept.'); });
function drawClaude(c) {
  if (!fc.contains(document.activeElement) || !drawClaude.done) { for (const e of fc.elements) if (e.name && e.name in c) e.type === 'checkbox' ? e.checked = c[e.name] : e.value = c[e.name]; claudeShape(); drawClaude.done = true; }
  fc.key.placeholder = c.stored ? 'Saved. Leave blank to keep it.' : 'sk-ant-'; $('#cl-forget').hidden = !c.stored; $('#cl-test').hidden = !c.stored;
  const usd = n => '$' + (n > 0 && n < .01 ? n.toFixed(4) : n.toFixed(2));
  $('#cl-state').textContent = !c.on ? 'Off. Nothing is sent anywhere.' + (c.stored ? ' Your key and settings are kept.' : '') : c.error || `On. ${usd(c.month)} of ${usd(c.budget)} used, ${usd(c.today)} today. Up to ${usd(c.left)} more today. Renews ${new Date(c.renews * 1000).toLocaleDateString()}.` + (c.ok ? ` Last recap ${when(c.ok)}.` : ''); $('#cl-state').classList.toggle('err', c.on && !!c.error);
  const picks = S.channels.map(ch => { const r = S.watch[ch.id] || {}, tg = on => Object.entries(r.tgs || {}).filter(([, t]) => t.recap === on).map(([i]) => label('tg', +i)), yes = tg(true), no = tg(false); return r.recap ? `${ch.name}: everything${no.length ? ' except ' + no.join(', ') : ''}` : yes.length ? `${ch.name}: only ${yes.join(', ')}` : ''; }).filter(Boolean);
  $('#cl-what').replaceChildren(...(picks.length ? picks.flatMap(t => [t, el('br')]) : ['Nothing is picked, so nothing is sent.']));
  $('#cl-meter').hidden = !c.on; $('#cl-meter').firstChild.style.width = Math.min(100, c.month / (c.budget || 1) * 100) + '%';
}
onForm(fc, async f => {
  const o = {}; for (const e of f.elements) if (e.name) o[e.name] = e.type === 'checkbox' ? e.checked : e.value;
  if (o.on && !last.claude.on && !confirm('Turn on Claude recaps? Transcripts of the channels and talkgroups you choose will be sent to Anthropic.')) return;
  const c = await api('claude', o); f.key.value = ''; await init(); drawClaude.done = false; drawClaude(c); toast(o.on ? 'Saved. Choose channels under Transcripts.' : 'Saved');
});
$('#cl-test').onclick = guard(async () => { const b = $('#cl-test'); b.disabled = true; try { $('#cl-out').textContent = (await api('claude/test', {})).text; $('#cl-out').hidden = false; } finally { b.disabled = false; await init(); } });
$('#cl-forget').onclick = guard(async () => { if (!confirm('Turn off recaps and remove the key from this computer? Delete the key in the Claude Console too if you do not need it.')) return; const c = await api('claude/forget', {}); await init(); drawClaude.done = false; drawClaude(c); toast('Turned off'); });

// ---- how this computer is doing
const bytes = n => n >= 1e9 ? (n / 1e9).toFixed(n < 1e10 ? 1 : 0) + ' GB' : n >= 1e6 ? (n / 1e6).toFixed(n < 1e7 ? 1 : 0) + ' MB' : Math.round(n / 1e3) + ' KB', pct = n => Math.round(n) + '%', rate = n => bytes(n) + '/s';
const svg = (t, a = {}, ...kids) => { const e = document.createElementNS('http://www.w3.org/2000/svg', t); for (const k in a) e.setAttribute(k, a[k]); e.append(...kids); return e; };
// i is the column in a history row, limit the line above which it is too much
const CHARTS = [{t: 'Processor', max: 100, f: pct, limit: 90, s: [{i: 1, n: 'Average'}], extra: r => `Peak ${pct(r[2])}`}, {t: 'Memory', max: 100, f: pct, limit: 90, s: [{i: 3, n: 'In use'}]}, {t: 'Storage', max: 100, f: pct, limit: 95, s: [{i: 4, n: 'In use'}]},
  {t: 'Network', f: rate, s: [{i: 5, n: 'Received', c: 'c1'}, {i: 6, n: 'Sent', c: 'c2'}]}, {t: 'Temperature', max: 100, f: n => Math.round(n) + ' °C', limit: 80, s: [{i: 7, n: 'Processor'}]}];
const stamp = (t, h) => new Date(t * 1000).toLocaleString([], h > 24 ? {month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit', hour12: false} : {hour: '2-digit', minute: '2-digit', hour12: false});
function chart(c, h, hours) {
  const rows = h.rows.filter(r => r[c.s[0].i] != null), W = Math.max(260, chart.w), H = 150, L = 64, R = 10, T = 10, B = 22, box = el('figure', {className: 'hchart'}), now_ = rows.at(-1);
  const top = c.max || (m => { const p = 10 ** Math.floor(Math.log10(m)); return [1, 2, 5, 10].find(k => k * p >= m) * p; })(Math.max(1000, ...rows.flatMap(r => c.s.map(s => r[s.i])))), x = t => L + (t - h.from) / (h.to - h.from) * (W - L - R), y = v => T + (1 - Math.min(v, top) / top) * (H - T - B);
  const g = svg('svg', {viewBox: `0 0 ${W} ${H}`, width: '100%', role: 'img', 'aria-label': `${c.t}, ${now_ ? c.s.map(s => `${s.n.toLowerCase()} ${c.f(now_[s.i])}`).join(', ') + ' at the end' : 'no data yet'}`});
  for (const v of [0, top / 2, top]) { g.append(svg('line', {x1: L, x2: W - R, y1: y(v), y2: y(v), class: 'grid_'})); const t = svg('text', {x: L - 7, y: y(v) + 4, 'text-anchor': 'end'}); t.textContent = c.f(v); g.append(t); }
  for (const k of [0, .5, 1]) { const t = svg('text', {x: L + k * (W - L - R), y: H - 5, 'text-anchor': k ? k === 1 ? 'end' : 'middle' : 'start'}); t.textContent = k === 1 ? 'now' : stamp(h.from + k * (h.to - h.from), hours); g.append(t); }
  if (c.limit) g.append(svg('line', {x1: L, x2: W - R, y1: y(c.limit), y2: y(c.limit), class: 'limit'}));
  for (const s of c.s) {
    let d = '', prev = 0, alone = [];  // a gap means the computer was off
    rows.forEach((r, i) => { const gap = r[0] - prev > h.step * 2.5; d += `${gap ? 'M' : 'L'}${x(r[0]).toFixed(1)} ${y(r[s.i]).toFixed(1)}`; if (gap && !(rows[i + 1]?.[0] - r[0] <= h.step * 2.5)) alone.push(r); prev = r[0]; });
    if (d) g.append(svg('path', {d, class: 'ln ' + (s.c || 'c1')})); for (const r of alone) g.append(svg('circle', {cx: x(r[0]), cy: y(r[s.i]), r: 2.5, class: 'pt ' + (s.c || 'c1')}));
  }
  const cross = svg('line', {y1: T, y2: H - B, class: 'cross', visibility: 'hidden'}), spots = c.s.map(s => svg('circle', {r: 4.5, class: 'spot ' + (s.c || 'c1'), visibility: 'hidden'})), tip = el('div', {className: 'htip', hidden: true}); g.append(cross, ...spots);
  const show = px => {
    if (!rows.length) return; const r = rows.reduce((a, b) => Math.abs(x(b[0]) - px) < Math.abs(x(a[0]) - px) ? b : a); show.at = rows.indexOf(r);
    cross.setAttribute('x1', x(r[0])); cross.setAttribute('x2', x(r[0])); cross.setAttribute('visibility', 'visible'); spots.forEach((p, k) => { p.setAttribute('cx', x(r[0])); p.setAttribute('cy', y(r[c.s[k].i])); p.setAttribute('visibility', 'visible'); });
    tip.replaceChildren(el('b', {textContent: c.s.length > 1 ? c.s.map(s => `${s.n} ${c.f(r[s.i])}`).join(', ') : c.f(r[c.s[0].i])}), el('span', {textContent: stamp(r[0], hours) + (c.extra ? ', ' + c.extra(r).toLowerCase() : '')})); tip.hidden = false;
    const k = x(r[0]) / W; tip.style.left = k * 100 + '%'; tip.style.transform = `translateX(${-k * 100}%)`;
  }, hide = () => { tip.hidden = true; for (const e of [cross, ...spots]) e.setAttribute('visibility', 'hidden'); };
  g.tabIndex = 0; g.addEventListener('pointermove', e => { const b = g.getBoundingClientRect(); show((e.clientX - b.left) / b.width * W); }); g.addEventListener('pointerdown', e => { const b = g.getBoundingClientRect(); show((e.clientX - b.left) / b.width * W); });
  g.addEventListener('pointerleave', e => { if (e.pointerType === 'mouse') hide(); }); g.addEventListener('blur', hide); g.addEventListener('focus', () => { if (tip.hidden) show(W); });
  g.addEventListener('keydown', e => { const n = {ArrowLeft: -1, ArrowRight: 1}[e.key]; if (n && rows.length) { e.preventDefault(); show(x(rows[Math.max(0, Math.min(rows.length - 1, (show.at ?? rows.length - 1) + n))][0])); } });
  box.append(el('figcaption', {}, el('b', {textContent: c.t}), ...(c.s.length > 1 ? c.s.map(s => el('span', {className: 'key_'}, el('i', {className: s.c}), s.n)) : []), ...(c.limit ? [el('span', {className: 'key_'}, el('i', {className: 'lim'}), 'Too high')] : [])), el('div', {className: 'hplot'}, g, tip));
  return box;
}
async function loadHealth() {
  const hours = +$('#h-range').value, d = await api('computer?hours=' + hours), n = d.now, a = d.about; if (!(page === 'settings' && showing() === 'system')) return;
  const span2 = s => s > 172800 ? Math.floor(s / 86400) + ' days' : s > 7200 ? Math.floor(s / 3600) + ' hours' : Math.floor(s / 60) + ' minutes';
  $('#h-low').replaceChildren(...d.low.map(x => el('div', {className: 'card lowcard', role: 'alert'}, el('b', {textContent: x.title}), el('p', {textContent: x.text}))));
  $('#h-about').textContent = `${a.name}, ${a.cores} cores, ${a.system}. Running for ${span2(a.up)}.`;
  const bad = new Set(d.low.map(x => x.what)), tile = (k, t, v, sub, part) => { const m = el('div', {className: 'big-meter' + (bad.has(k) ? ' bad' : '')}, el('i')); m.firstChild.style.width = Math.min(100, part) + '%'; return el('div', {className: 'stat'}, el('span', {textContent: t + (bad.has(k) ? ', too high' : '')}), el('b', {textContent: v}), ...(part == null ? [] : [m]), el('small', {textContent: sub})); };
  $('#h-now').replaceChildren(...(n.at ? [tile('cpu', 'Processor', pct(n.cpu), 'in the last 10 seconds', n.cpu), tile('mem', 'Memory', pct(n.mem), `${bytes(n.ram_free)} of ${bytes(n.ram)} free`, n.mem), tile('disk', 'Storage', pct(n.disk), `${bytes(n.free)} of ${bytes(n.size)} free`, n.disk),
    tile('net', 'Network', rate(n.rx + n.tx), `${rate(n.rx)} in, ${rate(n.tx)} out`), ...(n.temp ? [tile('temp', 'Temperature', Math.round(n.temp) + ' °C', 'slows down from 80 °C', n.temp)] : [])] : [el('p', {className: 'hint', textContent: 'The first reading takes ten seconds.'})]));
  $('#h-using').replaceChildren(...(d.using.length ? [el('table', {className: 'huse'}, el('thead', {}, el('tr', {}, ...['Part of ConvWatch', 'Processor', 'Memory'].map(t => el('th', {textContent: t})))), el('tbody', {}, ...d.using.map(u => el('tr', {}, el('td', {textContent: u.name}), el('td', {textContent: u.cpu.toFixed(1) + '%'}), el('td', {textContent: bytes(u.ram)})))))] : []));
  if (d.tight != null) $('#usage').textContent += ` The disk only has room for about ${d.tight} GB of recordings, so your ${S.max_gb} GB limit is never reached.`;
  const box = $('#h-charts'); if (box.contains(document.activeElement) || box.matches(':hover') && box.childElementCount && loadHealth.hours === hours) return;  // someone is reading it
  loadHealth.hours = hours; chart.w = box.clientWidth > 720 ? (box.clientWidth - 24) / 2 : box.clientWidth;
  const list = CHARTS.filter(c => c.t !== 'Temperature' || n.temp || d.history.rows.some(r => r[7] != null)); box.replaceChildren(...(d.history.rows.length ? list.map(c => chart(c, d.history, hours)) : [el('p', {className: 'hint', textContent: 'History starts now. The first points show after a few minutes.'})]));
  const every = Math.max(1, Math.ceil(d.history.rows.length / 48));
  $('#h-table .scroll').replaceChildren(el('table', {className: 'huse'}, el('thead', {}, el('tr', {}, ...['Time', ...list.flatMap(c => c.s.map(s => c.s.length > 1 ? s.n : c.t))].map(t => el('th', {textContent: t})))), el('tbody', {}, ...d.history.rows.filter((_, i) => i % every === 0).reverse().map(r => el('tr', {}, el('td', {textContent: stamp(r[0], hours)}), ...list.flatMap(c => c.s.map(s => el('td', {textContent: r[s.i] == null ? '' : c.f(r[s.i])}))))))));
}
$('#h-range').onchange = guard(async () => { $('#h-range').blur(); await loadHealth(); }); setInterval(() => { if (!document.hidden && page === 'settings' && showing() === 'system') loadHealth().catch(() => {}); }, 10000);
