'use strict';
// ---- the list of radios: find, select and remove
const picked_ = new Map(), rkey = r => r.type + r.id;  // chosen rows, kept while the list redraws around them
let radioRows = [];
function radioFilter(rows) {
  const f = $('#radio-tools'), find = f.find.value.trim().toLowerCase(), show = f.show.value;
  return radioRows = rows.filter(r => (show !== 'unnamed' || !names[r.type][r.id]) && (!find || showId(r.type, r.id).toLowerCase().includes(find) || (names[r.type][r.id] || r.talker || '').toLowerCase().includes(find)));
}
function pickBox(r) {
  const i = el('input', {type: 'checkbox', checked: picked_.has(rkey(r))}); i.setAttribute('aria-label', 'Select ' + showId(r.type, r.id));
  i.onchange = () => { i.checked ? picked_.set(rkey(r), r) : picked_.delete(rkey(r)); drawPicked(); }; return i;
}
function drawPicked() {
  const f = $('#radio-tools'), n = picked_.size, back = f.show.value === 'removed', all = $('#radio-all');
  $('#radio-remove').textContent = back ? n ? `Put ${n} back` : 'Put back' : n ? `Remove ${n}` : 'Remove'; $('#radio-remove').disabled = !n;
  const on = radioRows.filter(r => picked_.has(rkey(r))).length; all.checked = on > 0 && on === radioRows.length; all.indeterminate = on > 0 && on < radioRows.length;
}
$('#radio-all').onchange = e => { for (const r of radioRows) e.target.checked ? picked_.set(rkey(r), r) : picked_.delete(rkey(r)); document.querySelectorAll('#radios input[type=checkbox]').forEach(i => i.checked = e.target.checked); drawPicked(); };
$('#radio-tools').onsubmit = e => e.preventDefault();
$('#radio-tools').find.oninput = () => { picked_.clear(); clearTimeout(picked_.t); picked_.t = setTimeout(guard(() => loadNames('radios')), 200); };
$('#radio-tools').show.onchange = guard(async () => { picked_.clear(); await loadNames('radios'); });
const sendRadios = async (rows, more) => { for (const type of ['radio', 'mdc']) { const ids = rows.filter(r => r.type === type).map(r => r.id); if (ids.length) await api('radios/remove', {type, ids, ...more}); } };
$('#radio-remove').onclick = guard(async () => {
  const rows = [...picked_.values()], one = rows.length === 1 ? names[rows[0].type][rows[0].id] || showId(rows[0].type, rows[0].id) : `${rows.length} radio IDs`;
  if ($('#radio-tools').show.value === 'removed') { await sendRadios(rows, {back: true}); picked_.clear(); toast(`Put back ${one}`); return loadNames('radios'); }
  const f = openDialog('#drop-dialog', `Remove ${one}?`, async f => {
    if (f.calls.checked) {
      if (f.dataset.sure !== '1') { f.dataset.sure = '1'; f.querySelector('.primary').textContent = 'Delete them for good'; f.querySelector('.err').textContent = 'Their calls and recordings cannot be brought back. Kept recordings and incidents stay.'; return false; }
      for (const r of rows) { const filter = {radio: r.type === 'mdc' ? 'MDC ' + hex(r.id, 4) : r.id}; filter.upto = (await api('recordings?' + new URLSearchParams(filter))).upto; await api('recordings/delete', {filter, log: true}); }
    }
    await sendRadios(rows, {forever: f.forever.checked}); picked_.clear(); toast(`Removed ${one}`); await init(); await loadNames('radios');
  });
  const calm = () => { delete f.dataset.sure; f.querySelector('.primary').textContent = 'Remove'; f.querySelector('.err').textContent = ''; };
  calm(); f.calls.onchange = calm; f.calls.closest('label').hidden = !me.admin;
});

// ---- many recordings at once: download or delete
const recBox = $('#rec-dialog'), recForm = recBox.querySelector('form');
const recFilter = () => { const at = v => v ? Math.floor(new Date(v) / 1000) : '', o = {chan: recForm.chan.value, tg: recForm.tg.value, radio: recForm.radio.value.trim(), from: at(recForm.from.value), to: at(recForm.to.value)}; return Object.fromEntries(Object.entries(o).filter(([, v]) => v !== '')); };
let recNow = null, recTurn = 0;
async function countRecordings() {
  const turn = ++recTurn, sum = $('#rec-sum'), err = recForm.querySelector('.err'), down = $('#rec-down'), del = $('#rec-delete'); recNow = null; err.textContent = '';
  down.removeAttribute('href'); down.setAttribute('aria-disabled', 'true'); del.disabled = true; del.textContent = 'Delete';
  const filter = recFilter(); let r;
  try { r = await api('recordings?' + new URLSearchParams(filter)); } catch (x) { if (turn === recTurn) { sum.textContent = ''; err.textContent = x.message; } return; }
  if (turn !== recTurn) return;
  recNow = {...r, filter: {...filter, upto: r.upto}}; const s = n => n === 1 ? '' : 's', log = $('#rec-log').checked, free = r.recordings - r.held;
  sum.replaceChildren(el('b', {textContent: r.recordings ? `${r.recordings.toLocaleString()} recording${s(r.recordings)}, ${bytes(r.bytes)}` : 'No recordings match'}),
    el('span', {textContent: r.recordings ? `${air(r.ms)} of audio, ${when(r.first)} to ${when(r.last)}` : log && r.calls ? `${r.calls.toLocaleString()} call${s(r.calls)} without audio in the log` : 'Try a wider choice.'}),
    ...(r.held && me.admin ? [el('span', {textContent: `${r.held.toLocaleString()} ${r.held === 1 ? 'is' : 'are'} starred or in an incident. Deleting leaves ${r.held === 1 ? 'it' : 'them'} alone.`})] : []));
  if (r.recordings) { down.href = 'api/recordings.zip?' + new URLSearchParams(recNow.filter); down.removeAttribute('aria-disabled'); }
  del.disabled = !(log ? r.calls : free);
}
const recSoon = () => { recNow = null; $('#rec-delete').disabled = true; clearTimeout(recSoon.t); recSoon.t = setTimeout(guard(countRecordings), 300); };
recForm.oninput = recSoon; recForm.onsubmit = e => e.preventDefault(); $('#rec-close').onclick = () => recBox.close();
$('#rec-delete').onclick = async () => {
  const b = $('#rec-delete'), err = recForm.querySelector('.err'), log = $('#rec-log').checked; if (!recNow) return;
  const n = log ? recNow.calls : recNow.recordings - recNow.held, what = `${n.toLocaleString()} ${log ? 'call' : 'recording'}${n === 1 ? '' : 's'}`;
  if (b.dataset.sure !== what) { b.dataset.sure = what; b.textContent = `Delete ${what} for good`; err.textContent = 'This cannot be undone. Select the button again to delete.'; return; }
  delete b.dataset.sure; b.disabled = true; b.textContent = 'Deleting'; err.textContent = '';
  try { const r = await api('recordings/delete', {filter: recNow.filter, log}); toast(`Deleted ${(log ? r.calls : r.recordings).toLocaleString()} ${log ? 'calls' : 'recordings'}`); await countRecordings(); guard(refresh)(); } catch (x) { await countRecordings(); err.textContent = x.message; }
};
async function openRecordings(pre = {}) {
  await loadTalkgroupList(); recForm.reset(); delete $('#rec-delete').dataset.sure;
  for (const [k, v] of Object.entries(pre)) if (v) recForm[k].value = v;
  document.querySelectorAll('#rec-dialog [data-boss]').forEach(e => e.hidden = !me.admin); recBox.showModal(); await countRecordings();
}
recForm.addEventListener('input', () => { delete $('#rec-delete').dataset.sure; });
$('#rec-open').onclick = guard(() => { const f = $('#filters'); return openRecordings({chan: f.chan.value, tg: f.tg.value, radio: f.radio.value}); });
