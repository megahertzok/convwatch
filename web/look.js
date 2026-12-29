'use strict';
// ---- a color someone picked, made usable: the hue and richness stay, how light it is depends on where it is used
const rgbOf = x => [1, 3, 5].map(i => { const v = parseInt(x.slice(i, i + 2), 16) / 255; return v <= .04045 ? v / 12.92 : ((v + .055) / 1.055) ** 2.4; });
const hexOf = c => '#' + c.map(v => { v = Math.min(1, Math.max(0, v)); return Math.round((v <= .0031308 ? 12.92 * v : 1.055 * v ** (1 / 2.4) - .055) * 255).toString(16).padStart(2, '0'); }).join('');
const lum = c => .2126 * c[0] + .7152 * c[1] + .0722 * c[2], ratio = (a, b) => { const [x, y] = [lum(a), lum(b)].sort((p, q) => q - p); return (x + .05) / (y + .05); };
function oklch([r, g, b]) {
  const l = Math.cbrt(.4122214708 * r + .5363325363 * g + .0514459929 * b), m = Math.cbrt(.2119034982 * r + .6806995451 * g + .1073969566 * b), s = Math.cbrt(.0883024619 * r + .2817188376 * g + .6299787005 * b);
  const A = 1.9779984951 * l - 2.428592205 * m + .4505937099 * s, B = .0259040371 * l + .7827717662 * m - .808675766 * s;
  return [.2104542553 * l + .793617785 * m - .0040720468 * s, Math.hypot(A, B), (Math.atan2(B, A) * 180 / Math.PI + 360) % 360];
}
function fromOklch(L, C, h) {  // less rich until a screen can show it
  for (;; C *= .96) {
    const a = C * Math.cos(h * Math.PI / 180), b = C * Math.sin(h * Math.PI / 180), l = (L + .3963377774 * a + .2158037573 * b) ** 3, m = (L - .1055613458 * a - .0638541728 * b) ** 3, s = (L - .0894841775 * a - 1.291485548 * b) ** 3;
    const c = [4.0767416621 * l - 3.3077115913 * m + .2309699292 * s, -1.2684380046 * l + 2.6097574011 * m - .3413193965 * s, -.0041960863 * l - .7034186147 * m + 1.707614701 * s];
    if (C < .002 || c.every(v => v > -.002 && v < 1.002)) return c.map(v => Math.min(1, Math.max(0, v)));
  }
}
function ownColors(l, dark) {
  const ok = x => /^#[0-9a-f]{6}$/i.test(x || ''), main = ok(l.color) ? l.color : '#2f7fd1', [L, C, h] = oklch(rgbOf(main)), [, C2, h2] = oklch(rgbOf(ok(l.tint) ? l.tint : main)), white = [1, 1, 1], black = [0, 0, 0];
  const until = (from, step, good) => { let x = from; while (x > .05 && x < .99 && !good(fromOklch(x, C, h))) x += step; return fromOklch(x, C, h); };
  const back = fromOklch(dark ? .3 : .93, .02, h2), fill = fromOklch(Math.min(dark ? .86 : .74, Math.max(dark ? .46 : .3, L)), C, h);
  return {'--a': h.toFixed(1), '--h': h2.toFixed(1), '--bg2h': h2.toFixed(1), '--hk': Math.min(2, C2 / .09).toFixed(2), '--own': main, '--own-fill': hexOf(fill), '--own-on': ratio(fill, white) > ratio(fill, black) ? '#fff' : '#000',
    '--own-text': hexOf(until(dark ? Math.max(.6, L) : Math.min(.6, L), dark ? .01 : -.01, c => ratio(c, back) >= 5)), '--own-deep': hexOf(until(Math.min(.55, L), -.01, c => ratio(c, white) >= 5.5)), '--own-pale': hexOf(fromOklch(.85, Math.min(C, .08), h))};
}
const nearAlarm = x => { const [, C, h] = oklch(rgbOf(x)); return C > .08 && (h > 5 && h < 95); };
const OWN = Object.keys(ownColors({}, true));
// Runs before the page draws so the chosen colors never flash. The server's copy replaces this one after load.
function applyLook(l) {
  const r = document.documentElement, dark = matchMedia('(prefers-color-scheme: dark)').matches;
  r.dataset.theme = l.theme === 'light' || l.theme === 'dark' ? l.theme : dark ? 'dark' : 'light';
  r.dataset.style = l.style === 'new' ? 'new' : 'classic';
  r.dataset.accent = l.accent || 'green';
  const own = l.accent === 'custom' ? ownColors(l, r.dataset.theme === 'dark') : {}; for (const k of OWN) own[k] ? r.style.setProperty(k, own[k]) : r.style.removeProperty(k);
  applyLook.last = l;
}
try { applyLook(JSON.parse(localStorage.getItem('look')) || {}); } catch { applyLook({}); }
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', () => applyLook(applyLook.last));
