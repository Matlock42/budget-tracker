'use strict';
/* Shared helpers: DOM builder, API client with the session token, formatting, toasts. */
const B = {};

B.$ = (sel, root = document) => root.querySelector(sel);
B.$$ = (sel, root = document) => Array.from(root.querySelectorAll(sel));

/* h('div', {class:'x', onclick:fn, style:{width:'4px'}}, child, 'text'): children are text nodes, never HTML. */
B.h = function (tag, attrs, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'style') Object.assign(el.style, v);
    else if (k === 'text') el.textContent = v;
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k === 'value' || k === 'checked' || k === 'disabled' || k === 'selected') el[k] = v;
    else el.setAttribute(k, v === true ? '' : String(v));
  }
  const add = (kid) => {
    if (Array.isArray(kid)) kid.forEach(add);
    else if (kid instanceof Node) el.appendChild(kid);
    else if (kid !== null && kid !== undefined && kid !== false) el.appendChild(document.createTextNode(String(kid)));
  };
  kids.forEach(add);
  return el;
};

/* SVG markup built by charts.js is escaped there; this inserts it as a node. */
/* el.replaceChildren(null) inserts the TEXT "null"; this drops empty children first. */
B.set = (el, ...kids) => el.replaceChildren(...kids.flat(Infinity).filter((k) => k !== null && k !== undefined && k !== false));

B.svgNode = function (markup) {
  const t = document.createElement('template');
  t.innerHTML = markup.trim();
  return t.content.firstChild;
};

B.esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

/* ---------- formatting ---------- */
B.usd = function (cents, opts = {}) {
  const v = Math.abs(cents) / 100;
  const s = '$' + v.toLocaleString('en-US', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  return cents < 0 ? '-' + s : (opts.sign && cents > 0 ? '+' + s : s);
};
B.num = (v, d = 0) => v.toLocaleString('en-US', { minimumFractionDigits: d, maximumFractionDigits: d });
B.MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
B.monthName = (ym, year) => B.MONTHS[+ym.slice(5, 7) - 1] + (year ? ' ' + ym.slice(0, 4) : '');
B.dayLabel = (iso) => B.MONTHS[+iso.slice(5, 7) - 1] + ' ' + +iso.slice(8, 10);
B.periodLabel = (p, i, gran) => {
  if (gran === 'week') return B.dayLabel(p);
  return B.monthName(p) + (i === 0 || p.endsWith('-01') ? " '" + p.slice(2, 4) : '');
};
B.plural = (n, one, many) => `${B.num(n)} ${n === 1 ? one : (many || one + 's')}`;

/* ---------- storage (may be unavailable) ---------- */
B.store = {
  get(k, d) { try { const v = localStorage.getItem(k); return v === null ? d : v; } catch (e) { return d; } },
  set(k, v) { try { localStorage.setItem(k, v); } catch (e) { /* ignore */ } },
};

/* ---------- API ---------- */
B.token = null;
B.initToken = function () {
  const m = /^#t=([\w-]+)/.exec(location.hash);
  if (m) {
    try { sessionStorage.setItem('bt-token', m[1]); } catch (e) { /* ignore */ }
    B.token = m[1];
    history.replaceState(null, '', location.pathname + '#/dashboard');
  } else {
    try { B.token = sessionStorage.getItem('bt-token'); } catch (e) { B.token = null; }
  }
  return !!B.token;
};

B.api = async function (path, opts = {}) {
  const headers = { 'X-Budgeter-Token': B.token || '' };
  let body;
  if (opts.json !== undefined) { headers['Content-Type'] = 'application/json'; body = JSON.stringify(opts.json); }
  else if (opts.raw !== undefined) { headers['Content-Type'] = 'text/csv'; body = opts.raw; }
  let res;
  try {
    res = await fetch(path, { method: opts.method || (body !== undefined ? 'POST' : 'GET'), headers, body });
  } catch (e) {
    const err = new Error('Could not reach the Budgeter server. Is it still running in your terminal?');
    err.status = 0;
    throw err;
  }
  let data = null;
  try { data = await res.json(); } catch (e) { /* non-JSON */ }
  if (!res.ok) {
    const err = new Error((data && data.error) || `Request failed (${res.status}).`);
    err.status = res.status;
    throw err;
  }
  return data;
};

B.qs = function (obj) {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(obj)) {
    if (Array.isArray(v)) v.forEach((x) => p.append(k, x));
    else if (v !== null && v !== undefined && v !== '') p.set(k, v);
  }
  const s = p.toString();
  return s ? '?' + s : '';
};

/* ---------- toasts ---------- */
B.toast = function (message, opts = {}) {
  const box = B.$('#toasts');
  const t = B.h('div', { class: 'toast' + (opts.bad ? ' bad' : '') }, B.h('span', { text: message }));
  if (opts.action) {
    t.appendChild(B.h('button', { class: 'btn sec sm', type: 'button', onclick: () => { t.remove(); opts.action.run(); } }, opts.action.label));
  }
  box.appendChild(t);
  while (box.children.length > 3) box.firstChild.remove();      // never let notifications pile up over the content
  const ms = opts.action ? 12000 : 6000;
  setTimeout(() => t.remove(), ms);
  return t;
};

/* ---------- small shared widgets ---------- */
B.skeleton = (rows = 4) => B.h('div', { 'aria-busy': 'true', 'aria-label': 'Loading' },
  B.h('p', { class: 'sub', text: 'Loading…' }),
  ...Array.from({ length: rows }, (_, i) => B.h('div', { class: 'skel' + (i === 0 ? ' tall' : '') })));

B.errorCard = (err, retry) => B.h('div', { class: 'empty', role: 'alert' },
  B.h('h2', { text: 'That did not work' }),
  B.h('p', { class: 'err', text: err.message }),
  retry ? B.h('button', { class: 'btn', type: 'button', onclick: retry }, 'Try again') : null);

B.seg = function (label, options, current, onPick) {
  const el = B.h('span', { class: 'seg', role: 'group', 'aria-label': label });
  options.forEach(([val, text]) => el.appendChild(B.h('button', {
    type: 'button', 'aria-pressed': String(val === current),
    onclick: () => onPick(val),
  }, text)));
  return el;
};

B.select = function (label, options, current, onPick) {
  const sel = B.h('select', { 'aria-label': label, onchange: (e) => onPick(e.target.value) },
    options.map(([v, t]) => B.h('option', { value: v, selected: v === current }, t)));
  return sel;
};

B.bar = (pct) => B.h('i', { class: 'bar', style: { width: Math.max(pct, 0.4).toFixed(1) + '%' } });
