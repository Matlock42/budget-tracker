'use strict';
/* Boot, routing, sidebar, Dashboard, expanded charts, Overview. Transactions, Review and Import live in screens.js. */
B.views = B.views || {};
B.state = {
  meta: null,
  dash: { preset: '12m', gran: 'auto', ma: null, heat: 'quantile', cats: [], hidden: new Set(), labels: true },
  month: null,
};

const NAV = [
  ['Analyze', [['dashboard', 'Dashboard'], ['overview', 'Overview'], ['transactions', 'Transactions'], ['checks', 'Checks', false]]],
  ['Categorize', [['review', 'Review'], ['rules', 'Rules', false], ['categories', 'Categories', false]]],
  ['Data', [['import', 'Import'], ['settings', 'Settings', false]]],
];
const TITLES = { dashboard: 'Dashboard', overview: 'Overview', transactions: 'Transactions', review: 'Review', import: 'Import', chart: 'Chart' };

/* ---------------------------------------------------------------- sidebar */
B.buildSidebar = function () {
  const side = B.$('#side');
  side.replaceChildren(B.h('span', { class: 'brand', text: 'Budgeter' }));
  const nav = B.h('nav', { 'aria-label': 'Main' });
  for (const [group, items] of NAV) {
    nav.appendChild(B.h('h3', { text: group }));
    for (const [id, label, built] of items) {
      if (built === false) {
        nav.appendChild(B.h('span', { class: 'off', 'aria-disabled': 'true' }, label, B.h('span', { class: 'soon', text: 'Soon' })));
      } else {
        const a = B.h('a', { href: '#/' + id, 'data-route': id }, label);
        if (id === 'review') a.appendChild(B.h('span', { class: 'cnt', id: 'review-count', hidden: true }));
        nav.appendChild(a);
      }
    }
  }
  const dark = () => document.documentElement.getAttribute('data-theme') !== 'light';
  const compact = () => document.documentElement.getAttribute('data-density') === 'compact';
  const themeBtn = B.h('button', { class: 'btn sec sm', type: 'button', id: 'theme-btn' });
  const densBtn = B.h('button', { class: 'btn sec sm', type: 'button', id: 'density-btn' });
  const paint = () => { themeBtn.textContent = 'Theme: ' + (dark() ? 'Dark' : 'Light'); densBtn.textContent = 'Density: ' + (compact() ? 'Compact' : 'Comfortable'); };
  themeBtn.onclick = () => { const v = dark() ? 'light' : 'dark'; document.documentElement.setAttribute('data-theme', v); B.store.set('bt-theme', v); paint(); };
  densBtn.onclick = () => { const v = compact() ? 'comfortable' : 'compact'; document.documentElement.setAttribute('data-density', v); B.store.set('bt-density', v); paint(); };
  paint();
  side.append(nav, B.h('div', { class: 'foot' }, themeBtn, densBtn, B.h('small', { id: 'ver', text: '' })));
  B.$('#menu-btn').onclick = () => {
    const open = side.classList.toggle('open');
    B.$('#menu-btn').setAttribute('aria-expanded', String(open));
  };
};

B.refreshMeta = async function () {
  try {
    B.state.meta = await B.api('/api/meta');
  } catch (e) { return; }
  const m = B.state.meta, c = B.$('#review-count');
  if (c) { c.hidden = !m.pending_merchants; c.textContent = B.num(m.pending_merchants); c.setAttribute('aria-label', B.plural(m.pending_merchants, 'merchant') + ' to review'); }
  const v = B.$('#ver'); if (v) v.textContent = 'Version ' + m.version;
};

/* ---------------------------------------------------------------- router */
B.mount = function (node) {
  const main = B.$('#main');
  main.replaceChildren(node);
};

B.route = async function () {
  const hash = location.hash.replace(/^#\/?/, '');
  const [name, arg] = hash.split('/');
  const id = B.views[name] ? name : 'dashboard';
  B.$$('.side nav a').forEach((a) => (a.getAttribute('data-route') === (id === 'chart' ? 'dashboard' : id)
    ? a.setAttribute('aria-current', 'page') : a.removeAttribute('aria-current')));
  B.$('#side').classList.remove('open');
  B.$('#menu-btn').setAttribute('aria-expanded', 'false');
  document.title = (TITLES[id] || 'Budgeter') + ' · Budgeter';
  if (B.cleanup) { B.cleanup(); B.cleanup = null; }       // a screen can register teardown (keyboard handlers)
  const seq = (B.route.seq = (B.route.seq || 0) + 1);
  B.mount(B.skeleton());
  let node;
  try {
    node = await B.views[id](arg);
  } catch (e) {
    node = B.errorCard(e, () => B.route());
  }
  if (seq !== B.route.seq) return;                      // a newer navigation won
  B.mount(node);
  B.route.count = (B.route.count || 0) + 1;
  const h1 = B.$('#main h1');
  if (h1 && B.route.count > 1) { h1.setAttribute('tabindex', '-1'); h1.focus({ preventScroll: true }); }   // not on first load: the skip link stays the first Tab stop
  window.scrollTo(0, 0);
};

B.emptyState = (title, text, linkHref, linkText) => B.h('div', { class: 'empty' },
  B.h('h2', { text: title }), B.h('p', { text }),
  linkHref ? B.h('a', { class: 'btn', href: linkHref }, linkText) : null);

/* ---------------------------------------------------------------- dashboard */
B.dashParams = () => {
  const s = B.state.dash;
  return { preset: s.preset, gran: s.gran, ma: s.ma, heat: s.heat, cat: s.cats };
};
B.loadDash = () => B.api('/api/dashboard' + B.qs(B.dashParams()));

B.card = function (cls, title, subtitle, body, expandId) {
  return B.h('section', { class: 'card ' + cls },
    B.h('header', {}, B.h('div', {}, B.h('h2', { text: title }), subtitle ? B.h('p', { text: subtitle }) : null),
      expandId ? B.h('a', { class: 'btn sec sm', href: '#/chart/' + expandId, 'aria-label': 'Expand ' + title }, 'Expand') : null),
    body);
};

B.dashControls = function (d, onChange) {
  const s = B.state.dash, gran = d.range.granularity;
  return B.h('div', { class: 'ctl-row' },
    B.seg('Granularity', [['week', 'Week'], ['month', 'Month']], s.gran === 'auto' ? gran : s.gran, (v) => { s.gran = v; s.ma = null; onChange(); }),
    B.select('Range', [['12m', 'Last 12 months'], ['6m', 'Last 6 months'], ['ytd', 'Year to date'], ['all', 'All data']], s.preset, (v) => { s.preset = v; onChange(); }),
    B.select('Moving average window', [2, 3, 4, 6, 8, 12].map((n) => [String(n), `Moving average: ${n} ${gran}s`]), String(d.range.ma_window), (v) => { s.ma = +v; onChange(); }),
    B.h('span', { class: 'hint', text: `${d.range.start} to ${d.range.end}` }));
};

B.notices = function (d) {
  const n = d.notices, u = n.uncounted, paras = [];
  if (n.pending_rows) paras.push(B.h('p', {}, B.h('span', { class: 'warn', text: `${B.plural(n.pending_rows, 'transaction')} still ${n.pending_rows === 1 ? 'needs' : 'need'} a category. ` }),
    'They count in income and expenses, but not in the category charts. ', B.h('a', { href: '#/review' }, 'Review them')));
  if (u.count) paras.push(B.h('p', {}, B.h('span', { class: 'warn', text: `${B.plural(u.count, 'transfer')} (${B.usd(u.cents)}) ${u.count === 1 ? 'has' : 'have'} no matching account loaded` }),
    u.names.length ? ` (${u.names.join(', ')}). ` : '. ', 'Whatever they paid for is missing from spending, so net cash flow looks better than it is. Import that account to complete the picture.'));
  return paras.length ? B.h('div', { class: 'note' }, paras) : null;
};

B.ticker = function (d) {
  const mv = d.movers;
  if (!mv || !mv.rows.length) return B.h('p', { text: 'Not enough categorised spending yet to compare periods.' });
  const gran = d.range.granularity, tri = (up) => B.svgNode(`<svg width="10" height="10" viewBox="0 0 10 10" aria-hidden="true"><path fill="currentColor" d="${up ? 'M5 1 9 9H1z' : 'M5 9 1 1h8z'}"/></svg>`);
  return B.h('div', { class: 'tick' }, mv.rows.slice(0, 6).map((m) => {
    const cls = m.direction === 'new' ? 'nw' : m.direction === 'up' ? 'up' : 'dn';
    const txt = m.direction === 'new' ? 'new' : (m.pct > 0 ? '+' : '') + m.pct + '%';
    return B.h('div', { class: 'tile' }, B.h('b', { text: m.category }), B.h('span', { class: 'v', text: B.usd(m.current) }),
      B.h('span', { class: 'd ' + cls }, tri(m.direction !== 'down'), txt + ' ', B.h('span', { text: B.usd(m.change, { sign: true }) })));
  }));
};

B.chips = function (d, onToggle) {
  const hidden = B.state.dash.hidden;
  return B.h('div', { class: 'chips' }, Object.keys(d.series.categories).map((n, i) => B.h('button', {
    class: 'chip', type: 'button', 'aria-pressed': String(!hidden.has(n)), onclick: () => { hidden.has(n) ? hidden.delete(n) : hidden.add(n); onToggle(); },
  }, B.svgNode(`<svg width="22" height="10" viewBox="0 0 22 10" aria-hidden="true"><line class="ln s${i % 5}" x1="0" y1="5" x2="22" y2="5"/>${C.marker(i % 5, 11, 5, 's' + (i % 5), 3)}</svg>`),
    n, B.h('span', { class: 'n', text: B.usd(d.series.categories[n].reduce((a, b) => a + b, 0)) }))));
};

B.heatLegend = function (hm) {
  const sw = (l) => B.svgNode(`<svg width="14" height="14" aria-hidden="true"><rect class="hc l${l}" x=".5" y=".5" width="13" height="13" rx="2"/></svg>`);
  const thr = hm.thresholds;
  return [B.h('div', { class: 'legend' }, sw(0), B.h('span', { text: 'No spending' }), B.h('span', { text: 'Less' }), [1, 2, 3, 4, 5].map(sw), B.h('span', { text: 'More' })),
    B.h('p', { class: 'foot-note', text: hm.method === 'quantile'
      ? `Shades split your spending days into five equal groups. Darkest means more than ${thr.length ? B.usd(Math.round(thr[thr.length - 1])) : '$0.00'} in a day.`
      : `Shades scale evenly from $0 to your biggest day (${B.usd(hm.max)}).` })];
};
B.weekdays = function (hm) {
  const names = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'], mx = Math.max(...hm.weekday_avg);
  return B.h('div', { class: 'wd', role: 'list', 'aria-label': 'Average spending per weekday' }, hm.weekday_avg.map((v, i) =>
    B.h('div', { class: v === mx && mx > 0 ? 'hi' : '', role: 'listitem' }, B.h('b', { text: names[i] + (v === mx && mx > 0 ? ' (highest)' : '') }), B.h('span', { class: 'n', text: B.usd(v) }))));
};
B.merchantList = function (list) {
  if (!list.length) return B.h('p', { text: 'No spending in this range.' });
  const mx = list[0].cents;
  return B.h('ul', { class: 'mlist wide' }, list.map((m) => B.h('li', {}, B.h('span', { title: m.merchant, text: m.merchant }),
    B.h('span', { class: 'n', text: `${B.usd(m.cents)} · ${m.count}×` }), B.bar(m.cents / mx * 100))));
};

B.views.dashboard = async function () {
  let d;
  try { d = await B.loadDash(); } catch (e) {
    if (e.status === 409) return B.emptyState('No transactions yet', 'Import a bank or card export to see your dashboard.', '#/import', 'Import a file');
    throw e;
  }
  const page = B.h('div', {});
  const draw = async () => { const nd = await B.loadDash().catch((e) => { B.toast(e.message, { bad: true }); return null; }); if (nd) { d = nd; paint(); } };
  const trendBody = B.h('div', {});
  const paintTrends = () => trendBody.replaceChildren(B.chips(d, paintTrends), B.svgNode(C.trends(d, B.state.dash.hidden)));
  const paint = () => {
    const gran = d.range.granularity, unit = gran === 'week' ? 'week' : 'month';
    paintTrends();
    const flowCards = d.flow.length
      ? [B.card('c7', 'Net cash flow', `Income minus expenses, with a ${d.range.ma_window}-${unit} moving average`,
          [B.h('div', { class: 'chips' }, B.h('span', { class: 'chip static' }, B.svgNode('<svg width="22" height="10" aria-hidden="true"><line class="ln s0" x1="0" y1="5" x2="22" y2="5"/></svg>'), 'Net'),
            B.h('span', { class: 'chip static' }, B.svgNode('<svg width="22" height="10" aria-hidden="true"><line class="ma" x1="0" y1="5" x2="22" y2="5"/></svg>'), `${d.range.ma_window}-${unit} average`)),
            B.svgNode(C.net(d))], 'net'),
         B.card('c5', 'Income and expenses', 'Income above the line, expenses below', B.svgNode(C.bars(d)), 'bars'),
         B.card('c7', 'Category trends', 'Top 5 spending categories by total; choose others in the expanded view',
           d.series.periods.length && Object.keys(d.series.categories).length ? trendBody : B.h('p', { text: 'No categorised spending in this range yet. Review your transactions to fill this in.' }), 'trends'),
         B.card('c5', 'Savings rate', 'Net divided by income. A period with no income shows a gap, not 0%.', B.svgNode(C.savings(d)), 'savings'),
         B.card('c12', 'Spending by day', `Each square is a day, ${d.heatmap.days.length} days. Darker means more spent.`,
           [B.svgNode(C.heatmap(d.heatmap)), B.heatLegend(d.heatmap), B.weekdays(d.heatmap)], 'heatmap'),
         B.card('c12', 'Top merchants', 'Outflows by merchant over the whole range, with the number of rows', B.merchantList(d.merchants), 'merchants')]
      : [B.emptyState('Nothing in this range', 'Try a longer range.')];
    B.set(page,
      B.h('h1', { text: 'Dashboard' }),
      B.h('p', { class: 'sub', text: `${gran === 'week' ? 'Weekly' : 'Monthly'} view, ${d.range.start} to ${d.range.end}. Transfers are excluded.` }),
      B.dashControls(d, draw), B.notices(d),
      B.h('div', { class: 'grid' },
        B.card('c12', 'Movers', `${d.movers ? B.periodLabel(d.movers.current, 1, gran) + ' against ' + B.periodLabel(d.movers.previous, 1, gran) : 'Latest period against the one before'}, by spending category. Categories you haven't reviewed yet are not included.`, B.ticker(d)),
        flowCards));
  };
  paint();
  return page;
};

/* ---------------------------------------------------------------- expanded chart */
const CHARTS = {
  net: 'Net cash flow', bars: 'Income and expenses', trends: 'Category trends', savings: 'Savings rate', heatmap: 'Spending by day', merchants: 'Top merchants',
};

B.views.chart = async function (id) {
  if (!CHARTS[id]) return B.emptyState('Unknown chart', 'That chart does not exist.', '#/dashboard', 'Back to dashboard');
  const s = B.state.dash, page = B.h('div', {});
  let d;
  const periodRow = (r, i) => B.periodLabel(r.period, i, d.range.granularity);
  const table = (heads, rows) => B.h('div', { class: 'tw' }, B.h('table', {}, B.h('thead', {}, B.h('tr', {}, heads.map((t, i) => B.h('th', { class: i ? 'n' : '', text: t })))),
    B.h('tbody', {}, rows.map((r) => B.h('tr', {}, r.map((c, i) => B.h('td', { class: i ? 'n' : '', text: c })))))));
  const body = () => {
    const g = d.range.granularity;
    if (id === 'net') return [B.svgNode(C.net(d, { W: 900, H: 380, labels: s.labels })),
      table(['Period', 'Income', 'Expenses', 'Net', `${d.range.ma_window}-${g} average`], d.flow.map((r, i) => [periodRow(r, i), B.usd(r.income), B.usd(-r.expenses), B.usd(r.net), d.ma[i] === null ? '' : B.usd(d.ma[i])]))];
    if (id === 'bars') return [B.svgNode(C.bars(d, { W: 900, H: 380, labels: s.labels })),
      table(['Period', 'Income', 'Expenses', 'Net'], d.flow.map((r, i) => [periodRow(r, i), B.usd(r.income), B.usd(-r.expenses), B.usd(r.net)]))];
    if (id === 'savings') return [B.svgNode(C.savings(d, { W: 900, H: 380, labels: s.labels })),
      table(['Period', 'Net', 'Income', 'Savings rate'], d.flow.map((r, i) => [periodRow(r, i), B.usd(r.net), B.usd(r.income), r.savings_rate === null ? 'no income' : Math.round(r.savings_rate) + '%']))];
    if (id === 'trends') {
      const names = Object.keys(d.series.categories), per = d.series.periods;
      return [B.chips(d, () => page.replaceChildren(...layout())), B.svgNode(C.trends(d, s.hidden, { W: 900, H: 380, labels: s.labels })),
        table(['Category', ...per.map((p, i) => B.periodLabel(p, i, g)), 'Total'], names.map((n) => [n, ...d.series.categories[n].map((a) => B.num(a / 100)), B.num(d.series.categories[n].reduce((a, b) => a + b, 0) / 100)]))];
    }
    if (id === 'heatmap') {
      const top = d.heatmap.days.filter((x) => x.cents > 0).sort((a, b) => b.cents - a.cents).slice(0, 15);
      return [B.svgNode(C.heatmap(d.heatmap)), B.heatLegend(d.heatmap), B.weekdays(d.heatmap),
        B.h('h2', { text: 'Highest days' }), table(['Date', 'Spent', 'Rows'], top.map((x) => [x.date, B.usd(x.cents), String(x.count)]))];
    }
    return [B.merchantList(d.merchants)];
  };
  const controls = () => {
    const kids = [
      B.h('fieldset', {}, B.h('legend', { text: 'Granularity' }), B.seg('Granularity', [['week', 'Week'], ['month', 'Month']], s.gran === 'auto' ? d.range.granularity : s.gran, (v) => { s.gran = v; s.ma = null; reload(); })),
      B.h('fieldset', {}, B.h('legend', { text: 'Range' }), ...[['12m', 'Last 12 months'], ['6m', 'Last 6 months'], ['ytd', 'Year to date'], ['all', 'All data']].map(([v, t]) =>
        B.h('label', {}, B.h('input', { type: 'radio', name: 'range', checked: s.preset === v, onchange: () => { s.preset = v; reload(); } }), t))),
    ];
    if (id === 'net') kids.push(B.h('fieldset', {}, B.h('legend', { text: 'Moving average' }), B.select('Window', [2, 3, 4, 6, 8, 12].map((n) => [String(n), `${n} ${d.range.granularity}s`]), String(d.range.ma_window), (v) => { s.ma = +v; reload(); })));
    if (id === 'trends') {
      const filter = B.h('input', { type: 'search', id: 'cat-filter', placeholder: 'Type a category name', 'aria-label': 'Filter categories' });
      const list = B.h('div', { class: 'scroll', role: 'group', 'aria-label': 'Categories' });
      const chosen = new Set(Object.keys(d.series.categories));
      const paintList = () => list.replaceChildren(...d.series.available.filter((c) => c.name.toLowerCase().includes(filter.value.toLowerCase())).map((c) =>
        B.h('label', {}, B.h('input', { type: 'checkbox', checked: chosen.has(c.name), onchange: (e) => {
          e.target.checked ? chosen.add(c.name) : chosen.delete(c.name);
          if (!chosen.size) { chosen.add(c.name); e.target.checked = true; B.toast('Keep at least one category selected.'); return; }
          s.cats = Array.from(chosen); reload(true);          // legend toggles you made stay as they were
        } }), c.name, B.h('span', { class: 'n', style: { marginLeft: 'auto' }, text: B.usd(c.total) }))));
      filter.oninput = paintList; paintList();
      kids.push(B.h('fieldset', {}, B.h('legend', { text: 'Categories' }), filter, list));
    }
    if (id === 'heatmap') kids.push(B.h('fieldset', {}, B.h('legend', { text: 'Shading' }),
      ...[['quantile', 'Equal groups of days'], ['linear', 'Scale by biggest day']].map(([v, t]) => B.h('label', {}, B.h('input', { type: 'radio', name: 'heat', checked: s.heat === v, onchange: () => { s.heat = v; reload(); } }), t))));
    if (['net', 'bars', 'savings', 'trends'].includes(id)) kids.push(B.h('fieldset', {}, B.h('legend', { text: 'Display' }),
      B.h('label', {}, B.h('input', { type: 'checkbox', checked: s.labels, onchange: (e) => { s.labels = e.target.checked; page.replaceChildren(...layout()); } }), 'Show values on the chart')));
    kids.push(B.h('button', { class: 'btn sec', type: 'button', onclick: () => { Object.assign(s, { preset: '12m', gran: 'auto', ma: null, heat: 'quantile', cats: [], labels: true }); s.hidden.clear(); reload(); } }, 'Reset'));
    return B.h('aside', { class: 'card', 'aria-label': 'Chart options' }, kids);
  };
  const layout = () => [
    B.h('h1', { text: CHARTS[id] }),
    B.h('p', { class: 'sub' }, B.h('a', { href: '#/dashboard', text: 'Dashboard' }), ` / ${CHARTS[id]}. ${d.range.start} to ${d.range.end}.`),
    B.h('div', { class: 'two' }, B.h('section', { class: 'card' }, B.h('header', {}, B.h('div', {}, B.h('h2', { text: CHARTS[id] }))), body()), controls())];
  const reload = async (keepFocus) => {
    try { d = await B.loadDash(); } catch (e) { B.toast(e.message, { bad: true }); return; }
    page.replaceChildren(...layout());
    if (keepFocus) { const f = B.$('#cat-filter'); if (f) f.focus(); }
  };
  d = await B.loadDash();
  page.replaceChildren(...layout());
  return page;
};

/* ---------------------------------------------------------------- overview */
B.views.overview = async function () {
  let o;
  try { o = await B.api('/api/overview' + B.qs({ month: B.state.month })); } catch (e) {
    if (e.status === 409) return B.emptyState('No transactions yet', 'Import a bank or card export to see your monthly overview.', '#/import', 'Import a file');
    throw e;
  }
  const go = (m) => { B.state.month = m; B.route(); };
  const idx = o.available_months.indexOf(o.month), s = o.summary;
  const incomeLines = Object.entries(s.income_by_category).sort((a, b) => b[1] - a[1]);
  const catRows = o.categories.filter((c) => c.by_month[o.month]);
  const spendTotals = o.months.map((m) => o.categories.reduce((a, c) => a + (c.by_month[m] || 0), 0));
  const cell = (v) => (v ? B.num(v / 100, 2) : '-');
  const maxSp = Math.max(1, ...catRows.map((c) => c.by_month[o.month]));
  const mf = o.medical;
  return B.h('div', {},
    B.h('h1', { text: 'Overview' }),
    B.h('div', { class: 'ctl-row' },
      B.h('button', { class: 'btn sec sm', type: 'button', disabled: idx >= o.available_months.length - 1, onclick: () => go(o.available_months[idx + 1]), 'aria-label': 'Previous month' }, 'Previous'),
      B.select('Month', o.available_months.map((m) => [m, B.monthName(m, true)]), o.month, go),
      B.h('button', { class: 'btn sec sm', type: 'button', disabled: idx <= 0, onclick: () => go(o.available_months[idx - 1]), 'aria-label': 'Next month' }, 'Next')),
    B.h('p', { class: 'sub', text: `${B.monthName(o.month, true)} · ${B.plural(s.count, 'transaction')} · transfers excluded (${s.transfer_count})` }),
    B.h('p', { class: 'net-big', text: B.usd(s.net) }), B.h('div', { text: 'Net cash flow' }),
    B.h('dl', { class: 'led' }, incomeLines.flatMap(([n, v]) => [B.h('dt', { text: n }), B.h('dd', { class: 'n', text: B.usd(v) })]),
      B.h('dt', { class: 'tl', text: 'Total income' }), B.h('dd', { class: 'n tl', text: B.usd(s.income) }),
      B.h('dt', { text: 'Spending, categorised' }), B.h('dd', { class: 'n', text: B.usd(s.spending) }),
      B.h('dt', { class: 'warn', text: 'Unreviewed, money out' }), B.h('dd', { class: 'n', text: B.usd(s.unreviewed_out) }),
      B.h('dt', { class: 'warn', text: 'Unreviewed, money in' }), B.h('dd', { class: 'n', text: B.usd(s.unreviewed_in) })),
    B.h('div', { class: 'two' },
      B.h('section', {}, B.h('h2', { text: 'Spending by category' }), B.h('div', { class: 'tw' }, B.h('table', {},
        B.h('thead', {}, B.h('tr', {}, B.h('th', { text: 'Category' }), o.months.map((m) => B.h('th', { class: 'n', text: B.monthName(m) })), B.h('th', { text: 'Share' }))),
        B.h('tbody', {}, catRows.map((c) => B.h('tr', {}, B.h('td', { text: c.name }), o.months.map((m) => B.h('td', { class: 'n', text: cell(c.by_month[m]) })), B.h('td', {}, B.bar(c.by_month[o.month] / maxSp * 100)))),
          B.h('tr', { class: 'tot' }, B.h('td', { text: 'Spending, categorised' }), spendTotals.map((v) => B.h('td', { class: 'n', text: cell(v) })), B.h('td')),
          B.h('tr', { class: 'un' }, B.h('td', { text: `Unreviewed (${B.plural(s.unreviewed_count, 'row')} this month)` }), o.months.map((m) => B.h('td', { class: 'n', text: cell(o.unreviewed_by_month[m]) })), B.h('td', { text: 'not in spending' }))))),
        catRows.length ? null : B.h('p', { text: 'No categorised spending this month yet.' })),
      B.h('aside', {},
        B.h('div', { class: 'panel' }, B.h('h2', { text: 'Medical and FSA' }), B.h('p', { text: `${o.window.start} to ${o.window.end}` }),
          B.h('dl', { class: 'led' }, B.h('dt', { text: 'Medical, gross' }), B.h('dd', { class: 'n', text: B.usd(mf.gross) }), B.h('dt', { text: 'FSA Reimbursement' }), B.h('dd', { class: 'n', text: B.usd(mf.reimbursed) }),
            B.h('dt', { text: 'Out of pocket' }), B.h('dd', { class: 'n', text: B.usd(mf.net) })),
          B.h('p', { text: 'Only the Medical/Wellbeing category counts as medical, so this changes as you review.' })),
        B.h('div', { class: 'panel' }, B.h('h2', { text: 'Needs attention' }), B.h('p', { text: B.plural(B.state.meta ? B.state.meta.pending_merchants : 0, 'merchant') + ' waiting for a category.' }),
          B.h('a', { class: 'btn', href: '#/review' }, 'Open Review')))));
};

/* ---------------------------------------------------------------- boot */
window.addEventListener('DOMContentLoaded', async () => {
  B.buildSidebar();
  if (!B.initToken()) {
    B.mount(B.h('div', { class: 'empty' }, B.h('h1', { text: 'Open the private link' }),
      B.h('p', { text: 'This page needs the link printed in your terminal when you run python -m budgeter serve. It contains a key that keeps other websites out.' })));
    return;
  }
  await B.refreshMeta();
  window.addEventListener('hashchange', B.route);
  if (!location.hash || location.hash === '#') location.hash = '#/dashboard';
  B.route();
});
