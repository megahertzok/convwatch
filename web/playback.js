'use strict';
// ---- playback: a timeline of transmissions, played one after another
let recapOf = new Map(), reel = [], lanes = [], span = [0, 1], queue = null, waitTimer = 0;  // queue: null, or {at: index into reel, waiting: at the end}
const pf = $('#pb-filters'), TALK_GAP = 30;  // seconds of silence that end one conversation and start another
const laneOf = c => srcType(c) === 'mdc' ? 'c' + c.chan : c.to_radio ? 'p' : 't' + c.tgt;
const laneName = k => k[0] === 'c' ? chanName(+k.slice(1)) : k === 'p' ? 'Private calls' : label('tg', +k.slice(1));
const endOf = c => c.start + (c.ms || 0) / 1000;

function range() {
  const v = pf.range.value; $('#pb-day').hidden = v !== 'day';
  if (v !== 'day') return [Math.floor(Date.now() / 1000 - v * 3600), 0];
  if (!pf.day.value) { const d = new Date(); pf.day.value = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; }
  const [y, m, d] = pf.day.value.split('-').map(Number);
  return [new Date(y, m - 1, d) / 1000, new Date(y, m - 1, d + 1) / 1000];
}
async function loadTimeline() {
  await loadTalkgroupList();
  const [from, to] = range(), playing = queue && reel[queue.at]?.id;
  const rows = await api('timeline?' + new URLSearchParams({from, to, chan: pf.chan.value, tg: pf.tg.value, radio: pf.radio.value, say: pf.say.value}));
  // The newest recap of a conversation is shown with it.
  recapOf = new Map(); let mark = 0; for (const r of (await api('recaps?' + new URLSearchParams({from, to}))).sort((a, b) => a.id - b.id)) if (r.kind !== 'daily') { mark += r.id; for (const i of r.ids) recapOf.set(i, r); }
  loadQueue.soon(); wordsArrived(rows); const said = rows.reduce((n, c) => n + (c.text || '').length + (c.morse || '').length + c.keep, mark * 1e6);
  if (said === loadTimeline.said && rows.length === reel.length && rows.at(-1)?.id === reel.at(-1)?.id && rows[0]?.id === reel[0]?.id && loadTimeline.names === JSON.stringify(names)) return;
  loadTimeline.names = JSON.stringify(names); loadTimeline.said = said;
  reel = rows; lanes = [...new Set(rows.map(laneOf))].sort((a, b) => laneName(a).localeCompare(laneName(b)));
  if (rows.length) { const pad = Math.max(5, (endOf(rows.at(-1)) - rows[0].start) * .02); span = [rows[0].start - pad, Math.max(...rows.slice(-20).map(endOf)) + pad]; }
  if (playing) { const i = rows.findIndex(c => c.id === playing); if (i < 0) stopQueue(); else queue.at = i; }
  drawTimeline(); drawReel();
  if (queue?.waiting && queue.at < reel.length - 1) step(1);
}
function drawTimeline() {
  $('.pb').hidden = !reel.length;  // names first: they decide how much width is left
  $('#tl-names').replaceChildren(...lanes.map(k => el('div', {textContent: laneName(k), title: laneName(k)})));
  const body = $('#tl-body'), box = $('#tl-scroll'), fit = box.clientWidth || 600, secsWide = span[1] - span[0];
  const full = Math.max(fit, Math.min(400000, secsWide * 14)), z = $('#pb-zoom').value / 100, width = Math.round(fit * (full / fit) ** z);  // fully zoomed in, a 5 second call is 70 px
  const mid = (box.scrollLeft + fit / 2) / (body.offsetWidth || fit), x = t => (t - span[0]) / secsWide * width;
  const step_ = [10, 30, 60, 300, 600, 1800, 3600, 7200, 14400, 28800, 86400].find(s => s / secsWide * width > 74) || 86400, ticks = [];
  const zero = new Date(span[0] * 1000).setHours(0, 0, 0, 0) / 1000;
  for (let t = zero + Math.ceil((span[0] - zero) / step_) * step_; t < span[1]; t += step_) { const i = el('span', {textContent: new Date(t * 1000).toLocaleTimeString([], {hour12: false, hour: '2-digit', minute: '2-digit', ...(step_ < 60 ? {second: '2-digit'} : {})})}); i.style.left = x(t) + 'px'; ticks.push(i); }
  const blocks = reel.map((c, i) => {
    const b = el('button', {type: 'button', tabIndex: -1, className: c.emergency ? 'emerg' : c.morse ? 'keyed' : c.enc ? 'enc' : '', title: `${when(c.start)}, ${c.src ? label(srcType(c), c.src) : c.morse ? 'Morse code ' + c.morse : 'No ID'}, ${secs(c.ms)}`});
    b.style.left = x(c.start) + 'px'; b.style.width = Math.max(4, (c.ms || 0) / 1000 / secsWide * width - 1) + 'px'; b.style.top = 26 + lanes.indexOf(laneOf(c)) * 30 + 'px';
    b.dataset.i = i; return b;
  });
  body.style.width = width + 'px'; body.style.height = 30 + lanes.length * 30 + 'px';
  body.replaceChildren(el('div', {className: 'ticks'}, ...ticks), ...lanes.map((k, i) => { const l = el('div', {className: 'lane'}); l.style.top = 23 + i * 30 + 'px'; return l; }), ...blocks);
  box.scrollLeft = mid * width - fit / 2; markQueue();
}
$('#tl-body').onclick = guard(async e => {
  if (e.target.dataset.i) return start(+e.target.dataset.i);
  const t = span[0] + (e.clientX - $('#tl-body').getBoundingClientRect().left) / $('#tl-body').offsetWidth * (span[1] - span[0]), i = reel.findIndex(c => endOf(c) >= t);
  if (i >= 0) return start(i);  // an empty spot plays whatever came next
});
$('#pb-zoom').oninput = drawTimeline; window.addEventListener('resize', () => { if (page === 'playback') drawTimeline(); });
const MOST = 500, bundle = list => 'api/conversation?ids=' + list.slice(0, MOST).map(c => c.id).join(',') + (wantClean ? '&clean' : '');
function drawReel() {
  const all = $('#pb-all'); all.hidden = !reel.length || reel.length > MOST; all.href = bundle(reel); all.title = 'Everything shown here as one audio file';
  const out = [];
  for (let i = 0; i < reel.length;) {
    let j = i + 1, last = endOf(reel[i]); while (j < reel.length && reel[j].start - last <= TALK_GAP) { last = Math.max(last, endOf(reel[j])); j++; }
    const talk = reel.slice(i, j), box = el('section', {className: 'talk card'}), first = i, who = new Set(talk.map(c => c.src).filter(Boolean)).size;
    const b = el('button', {type: 'button'}, icon('play'), 'Play this conversation'); b.onclick = guard(() => start(first, j));
    const save = el('a', {className: 'btn', href: bundle(talk), download: ''}, icon('down'), 'Download'); save.title = 'The whole conversation as one audio file';
    const lens = talk.reduce((n, c) => n + (c.ms || 0), 0);
    box.append(el('div', {className: 'head'}, el('div', {}, el('b', {textContent: when(talk[0].start)}), el('small', {textContent: [`${talk.length} transmission${talk.length > 1 ? 's' : ''}`, air(lens), who > 1 ? who + ' radios' : ''].filter(Boolean).join(', ')})), el('div', {className: 'row'}, ...(may('keep') ? [star(null, talk)] : []), ...(canRecap() && talk.some(c => c.text && recapOk(c)) ? [(() => { const b = el('button', {type: 'button', textContent: 'Recap'}); b.onclick = guard(async () => { const r = await askRecap({ids: talk.map(c => c.id)}, b); box.querySelector('.recap')?.remove(); box.querySelector('.head').after(recapCard(r)); }); return b; })()] : []), ...(may('incidents') ? [button('Add to incident', () => addToIncident(talk))] : []), save, b)),
      ...[...new Set(talk.map(c => recapOf.get(c.id)).filter(Boolean))].map(recapCard),
      ...talk.map((c, k) => { const r = el('button', {type: 'button', className: 'tx'}, el('time', {textContent: new Date(c.start * 1000).toLocaleTimeString([], {hour12: false})}), el('b', {textContent: c.src ? label(srcType(c), c.src) : c.morse ? 'Morse code' : 'No ID'}), el('span', {textContent: laneName(laneOf(c)) + (c.emergency ? ', EMERGENCY' : '')}), el('i', {textContent: secs(c.ms)}), quote(c)); r.dataset.i = first + k; r.onclick = guard(() => start(first + k)); const get = el('a', {className: 'get', href: `api/audio/${c.id}?download`, download: ''}, icon('down')); get.setAttribute('aria-label', 'Download this transmission'); get.title = 'Download'; return el('div', {className: 'txrow'}, r, ...(c.flags ? [el('span', {className: 'tag t-no', textContent: c.flags.split(',').map(f => FLAGS[f]).join(', ')})] : []), get); }));
    out.push(box); i = j;
  }
  $('#pb-list').replaceChildren(...out.reverse());  // newest conversation on top, each one read downward
  $('#pb-empty').hidden = reel.length > 0; $('#pb-empty').textContent = 'No recordings in this time range. Try a longer one.'; markQueue();
}
async function start(i, stop) { if (!reel[i]) return; clearTimeout(waitTimer); queue = {at: i, stop}; const c = reel[i]; if (reel[i + 1]) audioUrl(c).then(() => audioUrl(reel[i + 1])).catch(() => {}); await play(c, true); show(); }
function stopQueue() { clearTimeout(waitTimer); queue = null; markQueue(); }
function step(n) {
  if (!queue) return;
  const i = queue.at + n, end = queue.stop || reel.length;
  if (i < 0) return start(0, queue.stop);
  if (i >= end) { if (!queue.stop && $('#pb-follow').checked) { queue.waiting = true; markQueue(); } else stopQueue(); return; }
  const {stop} = queue; return start(i, stop).catch(e => { toast(e.message); queue = {at: i, stop}; step(1); });  // a missing file must not end the show
}
$('#audio').addEventListener('ended', () => {
  if (!queue) return;
  const c = reel[queue.at], next = reel[queue.at + 1], real = next && $('#pb-gap').value === 'real' ? Math.min(10, Math.max(0, next.start - endOf(c))) : .25;
  waitTimer = setTimeout(() => step(1), real * 1000 / $('#pb-speed').value);
});
const go = n => { clearTimeout(waitTimer); step(n); };
$('#pl-prev').onclick = () => go($('#audio').currentTime > 2 ? 0 : -1); $('#pl-next').onclick = () => queue ? go(1) : guard(playOn)();
$('#pl-from').onclick = guard(async () => {  // from a single call on another page into its conversation
  const c = playingCall; for (const e of pf.elements) if (e.name && e.name !== 'range') e.value = '';
  const hours = (Date.now() / 1000 - c.start) / 3600 + .1, fits = [...pf.range.options].find(o => +o.value >= hours);
  pf.range.value = fits ? fits.value : 'day'; if (!fits) { const d = new Date(c.start * 1000); pf.day.value = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`; }
  if (c.tgt && !c.to_radio) { await loadTalkgroupList(); pf.tg.value = c.tgt; }
  location.hash = 'playback'; reel = []; await loadTimeline(); const i = reel.findIndex(x => x.id === c.id); if (i >= 0) await start(i);
});
$('#pb-play').onclick = guard(async () => { if (queue && !$('#audio').paused || queue?.waiting) { stopQueue(); $('#audio').pause(); } else await start(queue ? queue.at : 0); });
$('#pb-speed').onchange = e => { if (queue) $('#audio').playbackRate = +e.target.value; };
pf.oninput = () => { stopQueue(); later(); }; pf.onsubmit = e => e.preventDefault();
function markQueue() {
  const on = queue && (!$('#audio').paused || queue.waiting || waitTimer), c = queue && reel[queue.at];
  $('#pb-play').setAttribute('aria-pressed', !!on); $('#pb-play .txt').textContent = on ? 'Stop' : 'Play all';
  $('#pb-now').textContent = !queue ? `${reel.length} transmission${reel.length === 1 ? '' : 's'}, ${air(reel.reduce((n, c) => n + (c.ms || 0), 0))} of audio. Select any block to start there.`
    : queue.waiting ? 'Caught up. Waiting for the next call.' : `${queue.at + 1} of ${queue.stop || reel.length}: ${c.src ? label(srcType(c), c.src) : c.morse ? 'Morse code' : 'No ID'}, ${when(c.start)}`;
  for (const e of document.querySelectorAll('#tl-body [data-i],#pb-list [data-i]')) e.classList.toggle('now', !!queue && +e.dataset.i === queue.at);
}
function show() {  // keep the playing block in view, without yanking the page around
  const b = $('#tl-body .now'), box = $('#tl-scroll'); if (b && (b.offsetLeft < box.scrollLeft || b.offsetLeft + b.offsetWidth > box.scrollLeft + box.clientWidth)) box.scrollTo({left: b.offsetLeft - box.clientWidth / 3, behavior: 'smooth'});
}
