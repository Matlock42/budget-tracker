'use strict';
/* SVG chart builders. They return markup strings; all colour comes from CSS classes, so both themes work.
   Every chart carries a text alternative stating its values. */
const C = {};

C.nice = function (lo, hi, n = 4) {
  const span = Math.max(hi - lo, 1e-9), raw = span / n, mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw);
  return { lo: Math.floor(lo / step) * step, hi: Math.ceil(hi / step) * step, step };
};
C.k = (v) => v === 0 ? '$0' : (v < 0 ? '-' : '') + (Math.abs(v) >= 1000 ? '$' + +(Math.abs(v) / 1000).toFixed(2) + 'k' : '$' + Math.abs(v));

C.axes = function (W, H, L, R, T, B_, lo, hi, step, fmt = C.k) {
  const y = (v) => T + (hi - v) / (hi - lo) * (H - T - B_);
  let s = '';
  for (let t = lo; t <= hi + 1e-9; t += step) {
    const tv = Math.round(t * 1e6) / 1e6;
    s += `<line class="${Math.abs(tv) < 1e-9 ? 'z' : 'gl'}" x1="${L}" y1="${y(tv).toFixed(1)}" x2="${W - R}" y2="${y(tv).toFixed(1)}"/>` +
         `<text x="${L - 8}" y="${(y(tv) + 4).toFixed(1)}" text-anchor="end">${B.esc(fmt(tv))}</text>`;
  }
  return { y, s };
};
C.xs = (W, L, R, n) => Array.from({ length: n }, (_, i) => L + (i + 0.5) * (W - L - R) / n);
C.xlabels = function (x, H, periods, gran) {
  const every = Math.max(1, Math.ceil(periods.length / 12));
  return periods.map((p, i) => i % every === 0
    ? `<text x="${x[i].toFixed(1)}" y="${H - 8}" text-anchor="middle">${B.esc(B.periodLabel(p, i, gran))}</text>` : '').join('');
};
C.wrap = (W, H, inner, desc) => `<svg class="ch" viewBox="0 0 ${W} ${H}" role="img" aria-label="${B.esc(desc)}"><title>${B.esc(desc)}</title>${inner}</svg>`;
C.picks = function (vals) {
  const idx = vals.map((v, i) => [v, i]).filter(([v]) => v !== null);
  if (!idx.length) return new Set();
  return new Set([idx.reduce((a, b) => (b[0] > a[0] ? b : a))[1], idx.reduce((a, b) => (b[0] < a[0] ? b : a))[1], idx[idx.length - 1][1]]);
};
C.marker = function (shape, x, y, cls, r = 3.5) {
  const f = x.toFixed(1), g = y.toFixed(1);
  if (shape === 0) return `<circle class="mk ${cls}" cx="${f}" cy="${g}" r="${r}"/>`;
  if (shape === 1) return `<rect class="mk ${cls}" x="${(x - r).toFixed(1)}" y="${(y - r).toFixed(1)}" width="${2 * r}" height="${2 * r}"/>`;
  if (shape === 2) return `<path class="mk ${cls}" d="M${f} ${(y - r - 1).toFixed(1)} ${(x + r + 1).toFixed(1)} ${(y + r).toFixed(1)}H${(x - r - 1).toFixed(1)}z"/>`;
  if (shape === 3) return `<path class="mk ${cls}" d="M${f} ${(y - r - 1).toFixed(1)} ${(x + r + 1).toFixed(1)} ${g} ${f} ${(y + r + 1).toFixed(1)} ${(x - r - 1).toFixed(1)} ${g}z"/>`;
  return `<path class="mx ${cls}" d="M${(x - r).toFixed(1)} ${(y - r).toFixed(1)}l${2 * r} ${2 * r}m0 ${-2 * r}l${-2 * r} ${2 * r}"/>`;
};

C.net = function (d, opts = {}) {
  const net = d.flow.map((r) => r.net / 100), ma = d.ma.map((v) => (v === null ? null : v / 100));
  const W = opts.W || 640, H = opts.H || 250, L = 56, R = 20, T = 16, Bt = 30;
  const sc = C.nice(Math.min(0, ...net), Math.max(0, ...net));
  const { y, s: g } = C.axes(W, H, L, R, T, Bt, sc.lo, sc.hi, sc.step);
  const x = C.xs(W, L, R, net.length), gran = d.range.granularity, per = d.flow.map((r) => r.period);
  const pts = (vals) => vals.map((v, i) => (v === null ? null : `${x[i].toFixed(1)},${y(v).toFixed(1)}`)).filter(Boolean).join(' ');
  let s = g + `<polyline class="ln s0" points="${pts(net)}"/>`;
  if (ma.some((v) => v !== null)) s += `<polyline class="ma" points="${pts(ma)}"/>`;
  const pick = opts.labels ? new Set(net.keys()) : C.picks(net);
  net.forEach((v, i) => {
    s += C.marker(0, x[i], y(v), 's0');
    if (pick.has(i)) s += `<text class="v" x="${x[i].toFixed(1)}" y="${(y(v) + (v < 0 ? 16 : -9)).toFixed(1)}" text-anchor="middle">${v < 0 ? '-' : ''}$${B.num(Math.abs(v))}</text>`;
  });
  s += C.xlabels(x, H, per, gran);
  return C.wrap(W, H, s, 'Net cash flow per ' + gran + ': ' + d.flow.map((r) => `${B.periodLabel(r.period, 0, gran)} ${B.usd(r.net)}`).join(', '));
};

C.bars = function (d, opts = {}) {
  const inc = d.flow.map((r) => r.income / 100), exp = d.flow.map((r) => r.expenses / 100);
  const W = opts.W || 480, H = opts.H || 250, L = 52, R = 12, T = 16, Bt = 30;
  const top = C.nice(0, Math.max(1, ...inc, ...exp)), st = top.hi / top.step > 4 ? top.step * 2 : top.step;
  const { y, s: g } = C.axes(W, H, L, R, T, Bt, -top.hi, top.hi, st);
  const x = C.xs(W, L, R, inc.length), bw = Math.max(6, Math.min(26, (W - L - R) / inc.length * 0.6));
  let s = g;
  inc.forEach((v, i) => { if (v) s += `<rect class="pos" x="${(x[i] - bw / 2).toFixed(1)}" y="${y(v).toFixed(1)}" width="${bw.toFixed(1)}" height="${(y(0) - y(v)).toFixed(1)}"/>`; });
  exp.forEach((v, i) => { if (v) s += `<rect class="neg" x="${(x[i] - bw / 2).toFixed(1)}" y="${y(0).toFixed(1)}" width="${bw.toFixed(1)}" height="${(y(-v) - y(0)).toFixed(1)}"/>`; });
  if (opts.labels) {
    inc.forEach((v, i) => { if (v) s += `<text class="v" x="${x[i].toFixed(1)}" y="${(y(v) - 5).toFixed(1)}" text-anchor="middle">${C.k(Math.round(v))}</text>`; });
    exp.forEach((v, i) => { if (v) s += `<text class="v" x="${x[i].toFixed(1)}" y="${(y(-v) + 13).toFixed(1)}" text-anchor="middle">${C.k(-Math.round(v))}</text>`; });
  } else {
    const i1 = inc.indexOf(Math.max(...inc)), i2 = exp.indexOf(Math.max(...exp));
    s += `<text class="v" x="${x[i1].toFixed(1)}" y="${(y(inc[i1]) - 5).toFixed(1)}" text-anchor="middle">$${B.num(inc[i1])}</text>`;
    s += `<text class="v" x="${x[i2].toFixed(1)}" y="${(y(-exp[i2]) + 13).toFixed(1)}" text-anchor="middle">-$${B.num(exp[i2])}</text>`;
  }
  const per = d.flow.map((r) => r.period), gran = d.range.granularity, every = Math.max(1, Math.ceil(per.length / (opts.W ? 14 : 12)));
  s += per.map((p, i) => i % every === 0 ? `<text x="${x[i].toFixed(1)}" y="${H - 8}" text-anchor="middle">${B.esc(gran === 'week' ? B.dayLabel(p) : B.MONTHS[+p.slice(5, 7) - 1][0])}</text>` : '').join('');
  return C.wrap(W, H, s, 'Income above and expenses below per ' + gran + ': ' + d.flow.map((r) => `${B.periodLabel(r.period, 0, gran)} in ${B.usd(r.income)} out ${B.usd(r.expenses)}`).join(', '));
};

C.trends = function (d, hidden, opts = {}) {
  const names = Object.keys(d.series.categories), per = d.series.periods, gran = d.range.granularity;
  const shown = names.filter((n) => !hidden.has(n));
  const W = opts.W || 640, H = opts.H || 250, L = 56, R = 20, T = 16, Bt = 30;
  const peak = Math.max(1, ...shown.flatMap((n) => d.series.categories[n])) / 100;
  const sc = C.nice(0, peak);
  const { y, s: g } = C.axes(W, H, L, R, T, Bt, 0, sc.hi, sc.step);
  const x = C.xs(W, L, R, per.length);
  let s = g;
  names.forEach((n, si) => {
    if (hidden.has(n)) return;
    const v = d.series.categories[n].map((a) => a / 100), cls = 's' + (si % 5);
    s += `<polyline class="ln ${cls}" points="${v.map((a, i) => `${x[i].toFixed(1)},${y(a).toFixed(1)}`).join(' ')}"/>`;
    v.forEach((a, i) => {
      s += C.marker(si % 5, x[i], y(a), cls, 3);
      if (opts.labels && a >= sc.hi * 0.1) s += `<text class="v" x="${(x[i] + 7).toFixed(1)}" y="${(y(a) - 7).toFixed(1)}">$${B.num(a)}</text>`;
    });
  });
  s += C.xlabels(x, H, per, gran);
  return C.wrap(W, H, s, 'Spending by category per ' + gran + ': ' + shown.map((n) => n + ' ' + d.series.categories[n].map((a) => B.usd(a)).join(', ')).join('; '));
};

C.savings = function (d, opts = {}) {
  const rate = d.flow.map((r) => r.savings_rate), W = opts.W || 480, H = opts.H || 250, L = 52, R = 16, T = 16, Bt = 30;
  const vals = rate.filter((v) => v !== null);
  if (!vals.length) return C.wrap(W, H, `<text x="${W / 2}" y="${H / 2}" text-anchor="middle">No income in this range</text>`, 'No income in this range, so there is no savings rate.');
  const sc = C.nice(Math.min(0, ...vals), Math.min(100, Math.max(0, ...vals)));
  const { y, s: g } = C.axes(W, H, L, R, T, Bt, sc.lo, sc.hi, sc.step, (v) => `${+v.toFixed(1)}%`);
  const x = C.xs(W, L, R, rate.length), per = d.flow.map((r) => r.period), gran = d.range.granularity;
  let s = g, run = [];
  const flush = () => { if (run.length > 1) s += `<polyline class="ln sv" points="${run.join(' ')}"/>`; run = []; };
  rate.forEach((v, i) => {
    if (v === null) { flush(); s += `<text x="${x[i].toFixed(1)}" y="${(y(0) - 8).toFixed(1)}" text-anchor="middle">no income</text>`; }
    else run.push(`${x[i].toFixed(1)},${y(v).toFixed(1)}`);
  });
  flush();
  const pick = opts.labels ? new Set(rate.keys()) : C.picks(rate);
  rate.forEach((v, i) => {
    if (v === null) return;
    s += `<circle class="mk sv" cx="${x[i].toFixed(1)}" cy="${y(v).toFixed(1)}" r="3.5"/>`;
    if (pick.has(i)) s += `<text class="v" x="${x[i].toFixed(1)}" y="${(y(v) + (v < 0 ? 16 : -9)).toFixed(1)}" text-anchor="middle">${Math.round(v)}%</text>`;
  });
  const every = Math.max(1, Math.ceil(per.length / (opts.W ? 14 : 12)));
  s += per.map((p, i) => i % every === 0 ? `<text x="${x[i].toFixed(1)}" y="${H - 8}" text-anchor="middle">${B.esc(gran === 'week' ? B.dayLabel(p) : B.MONTHS[+p.slice(5, 7) - 1][0])}</text>` : '').join('');
  return C.wrap(W, H, s, 'Savings rate per ' + gran + ': ' + d.flow.map((r) => `${B.periodLabel(r.period, 0, gran)} ${r.savings_rate === null ? 'no income' : Math.round(r.savings_rate) + '%'}`).join(', '));
};

C.heatmap = function (hm) {
  const days = hm.days;
  if (!days.length) return C.wrap(300, 40, '<text x="0" y="24">No spending in this range</text>', 'No spending in this range.');
  const d0 = new Date(days[0].date + 'T00:00:00Z'), cell = 12, gap = 3, L = 30, T = 20;
  const start = new Date(d0.getTime() - d0.getUTCDay() * 86400000);          // weeks start on Sunday, like GitHub
  const ncols = Math.floor((new Date(days[days.length - 1].date + 'T00:00:00Z') - start) / 86400000 / 7) + 1;
  const W = L + ncols * (cell + gap) + 4, H = T + 7 * (cell + gap);
  let s = [[1, 'Mon'], [3, 'Wed'], [5, 'Fri']].map(([i, n]) => `<text x="${L - 6}" y="${T + i * (cell + gap) + cell - 2}" text-anchor="end">${n}</text>`).join('');
  let seen = null;
  for (const d of days) {
    const dt = new Date(d.date + 'T00:00:00Z'), col = Math.floor((dt - start) / 86400000 / 7), row = dt.getUTCDay();
    const x = L + col * (cell + gap), y = T + row * (cell + gap);
    if (dt.getUTCDate() <= 7 && row === 0 && dt.getUTCMonth() !== seen) { s += `<text x="${x}" y="${T - 6}">${B.MONTHS[dt.getUTCMonth()]}</text>`; seen = dt.getUTCMonth(); }
    const tip = `${['Sun', 'Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat'][row]}, ${B.dayLabel(d.date)}: ` + (d.cents ? `${B.usd(d.cents)} in ${B.plural(d.count, 'row')}` : 'no spending');
    s += `<rect class="hc l${d.level}" x="${x}" y="${y}" width="${cell}" height="${cell}" rx="2"><title>${B.esc(tip)}</title></rect>`;
  }
  const top = days.reduce((a, b) => (b.cents > a.cents ? b : a));
  return C.wrap(W, H, s, `Spending by day over ${days.length} days. Highest day ${top.date}, ${B.usd(top.cents)}. Five shades from lightest to darkest; outlined squares are days with no spending.`);
};
