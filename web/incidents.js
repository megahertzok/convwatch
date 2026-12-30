'use strict';
// ---- incidents
const toUnix = v => v ? Math.floor(new Date(v).getTime() / 1000) : null;
const forInput = t => { const d = new Date(t * 1000); return new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 19); };
let shownIncident = null;
function openIncident(id) { location.hash = 'incidents/' + id; }
async function loadIncidents() {
  const id = openIncident.id; $('#inc-all').hidden = !!id; $('#inc-one').hidden = !id;
  if (id) return drawIncident(id);
  const rows = await api('incidents'); $('#inc-none').hidden = rows.length > 0;
  $('#inc-list').replaceChildren(...rows.map(r => item(r.name, [`${r.calls} call${r.calls === 1 ? '' : 's'}, ${r.notes} note${r.notes === 1 ? '' : 's'}` + (r.first ? `. ${when(r.first)}` + (r.last > r.first ? ` to ${when(r.last)}` : '') : ''), `Started by ${r.by} ${when(r.made)}` + (r.closed ? '. Closed' : '')], r.closed ? 'off' : '', button('Open', () => openIncident(r.id)))));
}
async function drawIncident(id) {
  let d; try { d = await api('incident?id=' + id); } catch (e) { if (page !== 'incidents') return; toast(e.message); location.hash = 'incidents'; return; }
  if (openIncident.id !== id) return;
  const calls = d.items.filter(x => x.call).map(x => x.call), heard = calls.filter(c => c.has_audio); shownIncident = {id, heard};
  if (drawIncident.for !== id) { drawIncident.for = id; $('#f-note').reset(); $('#f-span').reset(); fillChannels(); await loadTalkgroupList(); const at = calls[0]?.start; if (at) { $('#f-span').from.value = forInput(at); $('#f-span').to.value = forInput(calls.at(-1).start + 60); } }
  $('#inc-name').textContent = d.name + (d.closed ? ' (closed)' : '');
  $('#inc-sum').textContent = [`Started by ${d.by} ${when(d.made)}.`, calls.length ? `${calls.length} call${calls.length > 1 ? 's' : ''}, ${air(calls.reduce((n, c) => n + (c.ms || 0), 0))} of audio.` : '', d.hidden ? `${d.hidden} more that your role does not include.` : '', calls.length > heard.length ? `${calls.length - heard.length} without a recording.` : ''].filter(Boolean).join(' ');
  const follows = async c => { const l = shownIncident?.id === id ? shownIncident.heard : heard, i = l.findIndex(x => x.id === c.id); return i < 0 ? null : l[i + 1] || null; };
  const all = el('button', {type: 'button', className: 'primary'}, icon('play'), 'Play all'); all.disabled = !heard.length; all.onclick = guard(() => play(heard[0], false, follows));
  const save = el('a', {className: 'btn', href: 'api/incident.zip?id=' + id, download: ''}, icon('down'), 'Export'); save.title = 'A zip with a page to read, the recordings and a spreadsheet';
  $('#inc-tools').replaceChildren(...(may('recordings') ? [all, save] : []), ...(canRecap() ? [(() => { const b = el('button', {type: 'button', textContent: 'Recap with Claude'}); b.onclick = guard(async () => { await askRecap({incident: id}, b); await drawIncident(id); toast('Added as a note'); }); return b; })()] : []), button('Rename', () => nameIncident(d)), button(d.closed ? 'Reopen' : 'Close', async () => { await api('incidents/save', {id, name: d.name, closed: !d.closed}); await drawIncident(id); }),
    button('Delete', async () => { if (!confirm(`Delete "${d.name}" and its notes? The calls stay in the call log and expire as usual.`)) return; await api('incidents/remove', {id}); location.hash = 'incidents'; toast('Incident deleted'); }));
  $('#inc-items').replaceChildren(...d.items.map(x => {
    const rm = el('button', {type: 'button', className: 'play'}, icon('x')); rm.setAttribute('aria-label', 'Remove from this incident'); rm.title = 'Remove from this incident';
    rm.onclick = guard(async () => { if (x.note && !confirm('Remove this note?')) return; await api('incidents/drop', {item: x.item}); await drawIncident(id); });
    if (x.note != null) return el('div', {className: 'inc note'}, el('time', {textContent: when(x.at)}), el('div', {}, el('p', {textContent: x.note}), el('small', {textContent: 'Note by ' + x.by})), rm);
    const c = x.call, go = el('button', {type: 'button', className: 'play'}, icon('play')); go.setAttribute('aria-label', 'Play recording'); go.onclick = guard(() => play(c, false, follows));
    const box = el('div', {className: 'inc' + (c.id === playingId ? ' now' : '')}, el('time', {textContent: when(c.start)}),
      el('div', {}, el('p', {}, c.src ? idButton(srcType(c), c.src) : c.morse ? 'Morse code' : 'No ID', ...(c.tgt ? [' to ', idButton(c.to_radio ? 'radio' : 'tg', c.tgt)] : []), ...(c.emergency ? [' ', el('span', {className: 'tag t-emerg', textContent: 'Emergency'})] : [])), el('small', {textContent: [S.channels.length > 1 ? chanName(c.chan) : '', c.ms ? secs(c.ms) : c.kind === 'signal' ? 'Signal, no voice' : '', c.has_audio ? '' : 'no recording'].filter(Boolean).join(', ')}), quote(c)), el('div', {className: 'row'}, ...(c.has_audio ? [go] : []), rm));
    box.dataset.call = c.id; return box;
  }));
}
$('#audio').addEventListener('play', () => document.querySelectorAll('#inc-items [data-call]').forEach(e => e.classList.toggle('now', +e.dataset.call === playingId)));
function nameIncident(d) {
  const f = openDialog('#inc-dialog', d ? 'Rename incident' : 'New incident', async f => { const r = await api('incidents/save', {id: d?.id, name: f.elements.name.value, closed: !!d?.closed}); d ? await drawIncident(d.id) : openIncident(r.id); });
  f.querySelector('.which').hidden = true; f.querySelector('.fresh').hidden = false; f.querySelector('.count').textContent = ''; f.elements.name.value = d?.name || ''; f.elements.name.focus();
}
$('#inc-new').onclick = () => nameIncident();
const addToIncident = guard(async calls => {
  const open = (await api('incidents')).filter(r => !r.closed), ids = calls.map(c => c.id);
  const f = openDialog('#inc-dialog', 'Add to incident', async f => {
    const id = f.elements.id.value, r = await api('incidents/add', id ? {id, ids} : {name: f.elements.name.value, ids});
    toast(r.added ? `${r.added} call${r.added > 1 ? 's' : ''} added` : 'Already in that incident');
  });
  f.querySelector('.count').textContent = `${ids.length} call${ids.length > 1 ? 's' : ''}`; f.querySelector('.which').hidden = !open.length;
  f.elements.id.replaceChildren(...open.map(r => el('option', {value: r.id, textContent: r.name})), el('option', {value: '', textContent: 'Start a new one'}));
  const shape = () => f.querySelector('.fresh').hidden = !!f.elements.id.value; f.elements.id.onchange = shape; shape();
});
$('#pl-inc').onclick = () => addToIncident([playingCall]);
onForm('#f-note', async f => { await api('incidents/note', {id: openIncident.id, text: f.text.value, at: toUnix(f.at.value)}); f.reset(); await drawIncident(openIncident.id); });
onForm('#f-span', async f => { const r = await api('incidents/add', {id: openIncident.id, from: toUnix(f.from.value), to: toUnix(f.to.value), chan: f.chan.value, tg: f.tg.value}); toast(r.added ? `${r.added} calls added` : 'All of those are already here'); await drawIncident(openIncident.id); });

// ---- audit log
const auRow = r => el('tr', {}, el('td', {textContent: when(r.at)}), el('td', {textContent: r.user}), el('td', {textContent: r.what}), el('td', {textContent: ({local: 'Own network', remote: 'Public address', 'command line': 'Command line'})[r.place] || r.place, title: r.ip}));
async function loadAudit(more) {
  const body = $('#audit'); if (!more && body.children.length > 200 && !loadAudit.fresh) return; loadAudit.fresh = false;
  const rows = await api('audit?' + new URLSearchParams({find: $('#au-filters').find.value, ...(more ? {before: loadAudit.last} : {})}));
  more ? body.append(...rows.map(auRow)) : body.replaceChildren(...rows.map(auRow)); if (rows.length) loadAudit.last = rows.at(-1).id;
  $('#au-more').hidden = rows.length < 200; $('#au-none').hidden = body.children.length > 0;
}
$('#au-filters').oninput = () => { loadAudit.fresh = true; later(); }; $('#au-filters').onsubmit = e => e.preventDefault(); $('#au-more').onclick = guard(() => loadAudit(true));

// ---- backup
function drawBackup() {
  $('#bk-pass').hidden = last.public; $('#f-backup').password.required = !last.public;
  $('#bk-last').textContent = last.backup ? `Last backup ${when(last.backup)}.` : 'No backup has been made yet.';
}
onForm('#f-backup', async f => {
  if (f.passphrase.value !== f.again.value) throw new Error('The two passphrases are not the same.');
  const body = {passphrase: f.passphrase.value, password: f.password.value};
  if (last.public) {  // keys are about to leave, so the passkey has to say yes once more
    try {
      const o = await api('passkey/options', {confirm: true}), c = await navigator.credentials.get({publicKey: {challenge: unb64(o.challenge), rpId: o.rp, userVerification: 'required'}});
      body.passkey = {id: c.id, client: b64(c.response.clientDataJSON), auth: b64(c.response.authenticatorData), signature: b64(c.response.signature)};
    } catch (e) { throw new Error(pkError(e)); }
  }
  const r = await fetch('api/backup', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)});
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || 'The backup failed.');
  const u = URL.createObjectURL(await r.blob()), d = new Date(), name = (S.department || 'ConvWatch').replace(/[^\w -]/g, '') + ` ${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}.cwbackup`;
  const a = el('a', {href: u, download: name}); document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(u), 60000);
  f.reset(); await init(); drawBackup(); toast('Backup downloaded');
});
const PART = {settings: 'Settings and channels', keys: 'Encryption keys', names: 'Names', users: 'Users and roles', alerts: 'Alerts'}, rs = $('#f-restore'), rsBox = $('#rs-parts');
const rsClear = () => { rsBox.hidden = true; rsBox.replaceChildren(); rs.querySelector('.primary').textContent = 'Open backup'; }; rs.file.onchange = rs.passphrase.oninput = rsClear;
onForm(rs, async f => {
  const file = await new Promise((ok, no) => { const r = new FileReader(); r.onload = () => ok(r.result.split(',')[1] || ''); r.onerror = () => no(new Error('That file could not be read.')); r.readAsDataURL(f.file.files[0]); });
  if (rsBox.hidden) {
    const b = await api('backup/read', {file, passphrase: f.passphrase.value});
    rsBox.replaceChildren(el('p', {textContent: `Made ${new Date(b.made * 1000).toLocaleString()}. Choose what to restore. It replaces what is here now.`}), ...Object.entries(b.parts).map(([k, t]) => el('label', {className: 'check'}, el('input', {type: 'checkbox', value: k, checked: true}), ` ${PART[k]}: ${t}`)));
    rsBox.hidden = false; f.querySelector('.primary').textContent = 'Restore'; return;
  }
  const parts = [...rsBox.querySelectorAll(':checked')].map(i => i.value);
  if (!confirm('Replace what is on this computer with the backup? ConvWatch restarts.' + (parts.includes('users') ? ' You then sign in with a username and password or passkey from the backup.' : ''))) return;
  await api('backup/restore', {file, passphrase: f.passphrase.value, parts}); f.reset(); rsClear(); toast('Restoring. This page comes back by itself.'); es?.close();
  for (let i = 0; i < 90; i++) { await new Promise(r => setTimeout(r, i ? 1000 : 4000)); try { if ((await fetch('api/signin')).ok) return location.reload(); } catch {} }
  throw new Error('ConvWatch has not come back yet. Run "sudo convwatch status" on the server.');
});
