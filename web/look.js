'use strict';
// Runs before the page draws so the chosen colors never flash. The server's copy replaces this one after load.
function applyLook(l) {
  const r = document.documentElement, dark = matchMedia('(prefers-color-scheme: dark)').matches;
  r.dataset.theme = l.theme === 'light' || l.theme === 'dark' ? l.theme : dark ? 'dark' : 'light';
  r.dataset.style = l.style === 'classic' ? 'classic' : 'new';
  r.dataset.accent = l.accent || 'green';
  applyLook.last = l;
}
try { applyLook(JSON.parse(localStorage.getItem('look')) || {}); } catch { applyLook({}); }
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => applyLook(applyLook.last));
