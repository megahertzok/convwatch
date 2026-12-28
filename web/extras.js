'use strict';
// ---- transcripts: the words light up as they are said, with a ball hopping from one to the next
const lyr = $('#lyrics'), ball = el('i', {className: 'ball'}), calm = matchMedia('(prefers-reduced-motion:reduce)');
let sung = [], ride = 0;
async function showWords(c) {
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
const quote = c => c.text ? el('q', {className: 'say', textContent: c.text}) : '';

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
  if (r.new.length) out.push(card('Heard for the first time', el('p', {className: 'newids'}, ...r.new.flatMap(x => [idButton(x.type, x.id), ' ']))));
  $('#rep-title').textContent = `${day(from)} to ${day(dayStart(to, -1))}`; $('#rep-body').replaceChildren(...out);
}
rf.oninput = () => guard(loadReport)(); rf.onsubmit = e => e.preventDefault(); $('#rep-print').onclick = () => { const was = document.documentElement.dataset.theme; document.documentElement.dataset.theme = 'light'; print(); document.documentElement.dataset.theme = was; };

// ---- what to watch for, per channel and talkgroup
const opt = (v, t) => el('option', {value: v, textContent: t});
const encOptions = () => [opt('', "Don't check"), opt('enc', 'Must be encrypted, any key'), ...keys.map(k => opt('kid:' + k.kid, 'Must be encrypted with ' + (k.label || 'key ' + k.kid))), opt('clear', 'Must be clear')];
async function drawWatch() {
  if ($('#watch-list').contains(document.activeElement) && drawWatch.dirty) return;
  drawWatch.dirty = false; const heard = await api('talkgroups');
  $('#watch-list').replaceChildren(...S.channels.map(c => {
    const w = {enc: '', unknown: false, text: false, tgs: {}, ...S.watch[c.id]}, voice = c.mode !== 'analog', f = el('form', {className: 'card watch'}), rows = el('div', {className: 'tgrules'});
    const enc = el('select', {}, ...encOptions()); if (![...enc.options].some(o => o.value === w.enc)) enc.append(opt(w.enc, 'Must be encrypted with key ' + w.enc.slice(4))); enc.value = w.enc;
    const tick = (on, t) => { const i = el('input', {type: 'checkbox', checked: on}); return [i, el('label', {className: 'check'}, i, ' ' + t)]; }, [unk, unkL] = tick(w.unknown, 'Flag unknown radios'), [txt, txtL] = tick(w.text, 'Make transcripts');
    function row(id, r = {}) {
      const three = v => { const s = el('select', {}, opt('', 'Same'), opt('1', 'Yes'), opt('0', 'No')); s.value = v == null ? '' : v ? '1' : '0'; return s; };
      const known = heard.find(t => String(t.id) === String(id)) || names.tg[id], pick = el('select', {}, ...(id && !known ? [opt(id, id)] : []), opt('', 'Choose a talkgroup'), ...[...new Set([...heard.map(t => t.id), ...Object.keys(names.tg).map(Number)])].sort((a, b) => a - b).map(t => opt(t, names.tg[t] ? `${names.tg[t]} (${t})` : t)), opt('other', 'Another ID'));
      const own = el('input', {inputMode: 'numeric', placeholder: 'Talkgroup ID', hidden: true}), e = el('select', {}, opt('same', 'Same'), ...encOptions()), u = three(r.unknown), t = three(r.text), rm = el('button', {type: 'button', textContent: 'Remove'});
      if (r.enc != null && ![...e.options].some(o => o.value === r.enc)) e.append(opt(r.enc, 'Must be encrypted with key ' + r.enc.slice(4)));
      pick.value = id || ''; e.value = r.enc ?? 'same'; pick.onchange = () => { own.hidden = pick.value !== 'other'; if (!own.hidden) own.focus(); };
      const box = el('div', {className: 'tgrule'}, el('label', {}, 'Talkgroup', pick, own), el('label', {}, 'Encryption', e), el('label', {}, 'Flag unknown radios', u), el('label', {}, 'Transcripts', t), rm); rm.onclick = () => { box.remove(); drawWatch.dirty = true; };
      box.value = () => { const i = pick.value === 'other' ? own.value.trim() : pick.value; if (!i) throw new Error('Choose a talkgroup for every row, or remove the row.'); return [i, {...(e.value === 'same' ? {} : {enc: e.value}), ...(u.value ? {unknown: u.value === '1'} : {}), ...(t.value ? {text: t.value === '1'} : {})}]; };
      return box;
    }
    const more = el('button', {type: 'button', textContent: 'Add a talkgroup'}); more.onclick = () => { rows.append(row()); drawWatch.dirty = true; };
    rows.append(...Object.entries(w.tgs).map(([i, r]) => row(i, r)));
    f.append(el('h2', {textContent: c.name}), el('div', {className: 'grid'}, ...(voice ? [el('label', {}, 'Encryption watchdog', enc)] : []), unkL, txtL),
      ...(voice ? [el('p', {className: 'hint', textContent: 'Talkgroups that should be treated differently. Same means the same as the channel.'}), rows, more] : []), el('p', {className: 'err'}), el('button', {className: 'primary', textContent: 'Save'}));
    f.oninput = () => drawWatch.dirty = true;
    onForm(f, async () => { await api('watch', {chan: c.id, rule: {enc: enc.value, unknown: unk.checked, text: txt.checked, tgs: Object.fromEntries([...rows.children].map(b => b.value()))}}); drawWatch.dirty = false; toast(c.name + ' saved'); await init(); });
    return f;
  }), ...(S.channels.length ? [] : [el('p', {className: 'hint', textContent: 'Add a channel first.'})]));
}
function drawSpeech(s) {
  const mb = n => (n / 1e6).toFixed(0), t = $('#speech-state'), slow = s.speed > 1 ? ` This computer needs ${s.speed.toFixed(1)} seconds for each second of audio, so busy times take a while to catch up.` : '';
  t.textContent = s.step === 'error' ? s.error : s.step === 'download' ? `Downloading the speech model, ${mb(s.count[0])} of ${mb(s.count[1])} MB.` : !s.wanted && !s.waiting ? 'Off. Turn on transcripts for a channel or talkgroup above.' : (s.waiting ? `${s.waiting} recording${s.waiting > 1 ? 's' : ''} waiting.` : 'Up to date.') + slow;
  t.classList.toggle('err', s.step === 'error');
}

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
    const btns = [...(mail ? [button(p.signed_in ? 'Sign in again' : 'Sign in', () => mailSignIn(p))] : []), ...(need ? [] : [button('Test', async () => { try { await api('alerts/test', {id: p.id}); toast('Sent. Check that it arrived.'); } finally { await init(); } })]), button('Edit', () => editAlert(p))];
    return item(p.name, [p.events.map(e => d.alert_events[e]).join(', ') + (chans ? '. Only ' + chans : ''), p.on ? now : 'Turned off'], p.on ? '' : 'off', ...btns);
  }));
  $('#alert-none').hidden = d.alerts.length > 0; if (!drawAlerts.done) { fill($('#f-report'), S); drawAlerts.done = true; }
}
function editAlert(p) {
  let kind = p?.kind || 'discord', made;
  const f = openDialog('#alert-dialog', p ? 'Edit ' + p.name : 'Add a destination', async f => {
    const o = {id: p?.id || '', kind, name: f.elements.name.value, on: !p || f.elements.on.checked, short: f.elements.short.checked, events: [...f.querySelectorAll('.events :checked')].map(i => i.value), chans: f.elements.allchans.checked ? null : [...f.querySelectorAll('.achans :checked')].map(i => +i.value)};
    for (const i of f.querySelectorAll('.fields [name]')) o[i.name] = i.value;
    made = (await api('alerts', o)).id; toast('Saved');
    if (kind === 'm365' || kind === 'google') setTimeout(() => { const n = last.alerts.find(x => x.id === made); if (n && !n.signed_in) mailSignIn(n); }, 400);
  }, p ? async () => { if (!confirm(`Remove ${p.name}?`)) return false; await api('alerts/remove', {id: p.id}); } : null);
  const pick = f.elements.kind, tick = (value, text, on) => el('label', {className: 'check'}, el('input', {type: 'checkbox', value, checked: on}), ' ' + text);
  pick.replaceChildren(...Object.entries(last.alert_kinds).map(([k, v]) => opt(k, v[0]))); pick.value = kind; pick.parentElement.hidden = !!p;
  f.elements.name.value = p?.name || ''; f.elements.short.checked = !!p?.short; f.elements.on.checked = !p || p.on; f.elements.on.parentElement.hidden = !p;
  f.querySelector('.events').replaceChildren(...Object.entries(last.alert_events).map(([k, t]) => tick(k, t, p ? p.events.includes(k) : !['unknown', 'command'].includes(k))));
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
$('#addalert').onclick = () => editAlert();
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
function drawExtras(d) { drawAlerts(d); drawSpeech(d.speech); if (!drawExtras.done) { fill($('#f-speech'), S); $('#f-words').keywords.value = S.keywords.join('\n'); drawExtras.done = true; } }
onForm('#f-words', async f => { S = await api('settings', {keywords: f.keywords.value.split(/[\n,]+/)}); f.keywords.value = S.keywords.join('\n'); toast(S.keywords.length ? 'Keywords saved' : 'No keywords are watched now'); });
onForm('#f-speech', f => saveSettings(f, 'Transcript settings saved')); onForm('#f-report', f => saveSettings(f, 'Weekly summary saved'));
