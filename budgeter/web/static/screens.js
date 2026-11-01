'use strict';
/* Transactions, Review and Import. */
B.views = B.views || {};

B.undo = async function (after) {
  try {
    const r = await B.api('/api/undo', { json: {} });
    B.toast('Undone: ' + r.undone);
    await B.refreshMeta();
    if (after) after();
  } catch (e) { B.toast(e.message, { bad: true }); }
};
B.undoAction = (after) => ({ label: 'Undo', run: () => B.undo(after) });
B.catOptions = (meta) => [['', '(none)'], ...meta.categories.map((c) => [c.name, c.name])];

/* ================================================================ transactions */
B.views.transactions = async function () {
  const meta = B.state.meta || (await B.api('/api/meta'));
  const T = (B.state.tx = B.state.tx || { q: '', account: '', category: '', status: 'all', start: '', end: '', offset: 0 });
  const LIMIT = 100, page = B.h('div', {}), results = B.h('div', {});
  let timer;
  const load = async () => {
    results.replaceChildren(B.skeleton(3));
    let r;
    try { r = await B.api('/api/transactions' + B.qs({ ...T, limit: LIMIT })); } catch (e) { results.replaceChildren(B.errorCard(e, load)); return; }
    const from = r.total ? T.offset + 1 : 0, to = Math.min(T.offset + LIMIT, r.total);
    if (!r.total) { results.replaceChildren(B.emptyState('No transactions match', 'Try clearing a filter.')); return; }
    results.replaceChildren(
      B.h('p', { class: 'hint', text: `${B.plural(r.total, 'transaction')} · net ${B.usd(r.sum_cents)}` }),
      B.h('div', { class: 'tw' }, B.h('table', {},
        B.h('thead', {}, B.h('tr', {}, ['Date', 'Account', 'Description'].map((t) => B.h('th', { text: t })), B.h('th', { class: 'n', text: 'Amount' }), B.h('th', { text: 'Category' }), B.h('th', { text: 'How' }))),
        B.h('tbody', {}, r.rows.map((t) => {
          const how = B.h('td', {}, t.cat_method ? B.h('span', { class: 'tag ok', text: t.cat_method }) : (t.suggestion ? B.h('span', { class: 'tag', text: '? ' + t.suggestion }) : B.h('span', { class: 'tag held', text: 'unreviewed' })));
          const sel = B.h('select', { 'aria-label': `Category for ${t.description.slice(0, 40)}, ${t.txn_date}`, onchange: async (e) => {
            const prev = t.category || '', val = e.target.value;
            try {
              await B.api('/api/transactions/category', { json: { ids: [t.id], category: val || null } });
              t.category = val || null; how.replaceChildren(val ? B.h('span', { class: 'tag ok', text: 'manual' }) : B.h('span', { class: 'tag held', text: 'unreviewed' }));
              B.toast(val ? `Set to ${val}.` : 'Sent back to Review.', { action: B.undoAction(load) });
              B.refreshMeta();
            } catch (err) { e.target.value = prev; B.toast(err.message, { bad: true }); }
          } }, B.catOptions(meta).map(([v, n]) => B.h('option', { value: v, selected: v === (t.category || '') }, n)));
          return B.h('tr', {}, B.h('td', { class: 'mono', text: t.txn_date }), B.h('td', { text: t.account }),
            B.h('td', { class: 'wrap', title: t.merchant_key, text: t.description }), B.h('td', { class: 'n', text: B.usd(t.amount_cents) }), B.h('td', {}, sel), how);
        })))),
      B.h('div', { class: 'pager' },
        B.h('button', { class: 'btn sec sm', type: 'button', disabled: T.offset === 0, onclick: () => { T.offset = Math.max(0, T.offset - LIMIT); load(); } }, 'Previous'),
        B.h('span', { text: `${B.num(from)} to ${B.num(to)} of ${B.num(r.total)}` }),
        B.h('button', { class: 'btn sec sm', type: 'button', disabled: T.offset + LIMIT >= r.total, onclick: () => { T.offset += LIMIT; load(); } }, 'Next')));
  };
  const change = (k) => (e) => { T[k] = e.target.value; T.offset = 0; load(); };
  const search = B.h('input', { type: 'search', placeholder: 'Search description or merchant', 'aria-label': 'Search transactions', value: T.q, oninput: (e) => { T.q = e.target.value; T.offset = 0; clearTimeout(timer); timer = setTimeout(load, 250); } });
  page.append(B.h('h1', { text: 'Transactions' }), B.h('p', { class: 'sub', text: 'Search, filter, and change any category. Changes can be undone.' }),
    B.h('div', { class: 'ctl-row' }, search,
      B.select('Account', [['', 'All accounts'], ...meta.accounts.map((a) => [a.name, a.name])], T.account, (v) => { T.account = v; T.offset = 0; load(); }),
      B.select('Category', [['', 'All categories'], ['__none__', 'Uncategorised'], ...meta.categories.map((c) => [c.name, c.name])], T.category, (v) => { T.category = v; T.offset = 0; load(); }),
      B.select('Status', [['all', 'Any status'], ['pending', 'Needs a category'], ['suggested', 'Has a suggestion'], ['categorised', 'Categorised']], T.status, (v) => { T.status = v; T.offset = 0; load(); }),
      B.h('label', { class: 'lbl' }, 'From', B.h('input', { type: 'date', value: T.start, onchange: change('start') })),
      B.h('label', { class: 'lbl' }, 'To', B.h('input', { type: 'date', value: T.end, onchange: change('end') }))),
    results);
  load();
  return page;
};

/* ================================================================ review */
B.views.review = async function () {
  const meta = B.state.meta || (await B.api('/api/meta'));
  const cats = meta.categories;
  const R = { groups: [], total_groups: 0, total_rows: 0, sel: null, filter: '', detail: null, catFilter: '', active: -1, save: true, pattern: '', touched: false, busy: false };
  const page = B.h('div', {}), listBox = B.h('div', { class: 'queue' }), queueBox = B.h('div', {}), inspectorBox = B.h('aside', { class: 'panel inspector', 'aria-label': 'Merchant details' });
  let ruleTimer, filterTimer, searchInput = null, catInput = null;

  const cur = () => R.groups.find((g) => g.key === R.sel) || null;
  const catList = () => {
    const g = cur(), f = R.catFilter.toLowerCase();
    let list = cats.filter((c) => c.name.toLowerCase().includes(f));
    if (g && g.suggested) list = [...list.filter((c) => c.name === g.suggested), ...list.filter((c) => c.name !== g.suggested)];
    return list;
  };
  const chosen = () => { const l = catList(); return R.active >= 0 && l[R.active] ? l[R.active].name : null; };

  async function loadQueue() {
    const r = await B.api('/api/review' + B.qs({ limit: 300, q: R.filter }));
    Object.assign(R, { groups: r.groups, total_groups: r.total_groups, total_rows: r.total_rows });
    if (!cur()) R.sel = R.groups.length ? R.groups[0].key : null;
  }
  async function loadDetail() {
    const g = cur();
    if (!g) { R.detail = null; return; }
    R.catFilter = ''; R.touched = false; R.pattern = '';
    R.active = g.suggested && !g.held ? 0 : -1;
    const cat = g.held ? null : chosen();
    R.detail = await B.api('/api/review/group' + B.qs({ key: g.key, category: cat }));
    if (R.detail.rule && R.detail.rule.pattern) R.pattern = R.detail.rule.pattern;
  }
  async function refreshRule() {
    const g = cur(), cat = chosen();
    if (!g || g.held || !cat) { if (R.detail) R.detail.rule = null; paintRule(); return; }
    if (R.busy) return;                                   // a decision is being applied; the preview would be stale
    try {
      const r = await B.api('/api/review/group' + B.qs({ key: g.key, category: cat, pattern: R.touched ? R.pattern : '' }));
      R.detail.rule = r.rule; if (!R.touched && r.rule && r.rule.pattern) { R.pattern = r.rule.pattern; if (els.pattern) els.pattern.value = R.pattern; }
    } catch (e) { /* keep the previous preview */ }
    paintRule();
  }
  const els = {};

  /* ---- queue (left) ---- */
  function paintQueue() {
    if (!searchInput) searchInput = B.h('input', { type: 'search', placeholder: 'Filter merchants', 'aria-label': 'Filter merchants', value: R.filter,
      oninput: (e) => { R.filter = e.target.value; clearTimeout(filterTimer); filterTimer = setTimeout(async () => { await loadQueue(); await loadDetail(); paintQueue(); paintInspector(); }, 250); } });
    const rows = R.groups.map((g) => {
      const tr = B.h('tr', { class: 'click' + (g.key === R.sel ? ' sel' : ''), tabindex: '0', 'aria-current': g.key === R.sel ? 'true' : null,
        onclick: () => select(g.key), onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); select(g.key); focusCat(); } } },
        B.h('td', { class: 'wrap', text: g.key }), B.h('td', { class: 'n', text: String(g.n) }), B.h('td', { class: 'n', text: B.num(Math.abs(g.total_cents) / 100, 2) }),
        B.h('td', {}, g.held ? B.h('span', { class: 'tag held', text: 'held: manual' }) : g.suggested ? B.h('span', { class: 'tag', text: 'suggests ' + g.suggested }) : (g.bank_categories[0] ? 'bank: ' + g.bank_categories[0] : '')));
      return tr;
    });
    B.set(listBox,
      R.groups.length ? B.h('div', { class: 'tw' }, B.h('table', {}, B.h('thead', {}, B.h('tr', {}, B.h('th', { text: 'Merchant' }), B.h('th', { class: 'n', text: 'Rows' }), B.h('th', { class: 'n', text: 'Total' }), B.h('th', { text: 'Hint' }))), B.h('tbody', {}, rows)))
        : B.emptyState(R.filter ? 'No merchants match' : 'Nothing to review', R.filter ? 'Try a different filter.' : 'Every transaction has a category.'),
      R.total_groups > R.groups.length ? B.h('p', { class: 'hint', text: `Showing the ${R.groups.length} merchants with the most rows. The rest appear as you work through these.` }) : null);
    B.set(queueBox, B.h('div', { class: 'ctl-row' }, searchInput), listBox, B.h('p', { class: 'hint' }, B.h('kbd', { text: 'j' }), ' ', B.h('kbd', { text: 'k' }), ' move · ', B.h('kbd', { text: '/' }), ' choose a category · type to filter · ', B.h('kbd', { text: '↑' }), ' ', B.h('kbd', { text: '↓' }), ' pick · ',
        B.h('kbd', { text: 'Enter' }), ' apply · ', B.h('kbd', { text: 's' }), ' skip · ', B.h('kbd', { text: 'u' }), ' undo'));
    const sub = B.$('#review-sub'); if (sub) sub.textContent = `${B.plural(R.total_groups, 'merchant')} · ${B.plural(R.total_rows, 'row')} · one decision per merchant`;
  }
  async function select(key) {
    if (R.sel === key) return;
    R.sel = key; await loadDetail(); paintQueue(); paintInspector();
  }
  const focusCat = () => { if (catInput) catInput.focus(); };
  const move = (d) => {
    const i = R.groups.findIndex((g) => g.key === R.sel), n = Math.min(R.groups.length - 1, Math.max(0, i + d));
    if (R.groups[n]) select(R.groups[n].key).then(() => { const row = B.$('tr.sel', queueBox); if (row) row.scrollIntoView({ block: 'nearest' }); });
  };

  /* ---- inspector (right) ---- */
  function paintRule() {
    if (!els.ruleLine) return;
    const g = cur(), r = R.detail && R.detail.rule;
    if (!g || g.held) { els.ruleLine.textContent = ''; return; }
    if (!chosen()) { els.ruleLine.textContent = 'Choose a category to see what a rule would match.'; return; }
    if (!r) { els.ruleLine.textContent = ''; return; }
    if (r.error) { els.ruleLine.textContent = r.error; els.ruleLine.className = 'hint err'; return; }
    els.ruleLine.className = 'hint';
    els.ruleLine.textContent = `Matches ${B.plural(r.matches, 'row')}` + (r.pending !== g.n ? `, ${B.plural(r.pending - g.n, 'other pending row')}` : '') +
      (r.disagrees ? `. ${B.plural(r.disagrees, 'row')} you already categorised elsewhere would disagree.` : '.');
  }
  function paintList() {
    const l = catList();
    els.list.replaceChildren(...l.slice(0, 40).map((c, i) => B.h('li', { role: 'option', id: 'opt-' + i, 'aria-selected': String(i === R.active),
      onmousedown: (e) => { e.preventDefault(); R.active = i; paintList(); refreshRule(); } }, c.name,
      cur() && cur().suggested === c.name ? B.h('span', { class: 'tag', text: 'suggested' }) : null)));
    if (!l.length) els.list.appendChild(B.h('li', { text: 'No category matches.' }));
    catInput.setAttribute('aria-activedescendant', R.active >= 0 ? 'opt-' + R.active : '');
    const act = B.$('[aria-selected=true]', els.list); if (act) act.scrollIntoView({ block: 'nearest' });
    if (els.apply) { const c = chosen(), g = cur(); els.apply.disabled = !c || R.busy; els.apply.textContent = c ? `Categorize ${B.plural(g.n, 'row')} as ${c}` : 'Choose a category'; }
  }
  function paintInspector() {
    const g = cur();
    Object.keys(els).forEach((k) => delete els[k]); catInput = null;
    if (!g) { inspectorBox.replaceChildren(B.h('p', { text: R.filter ? '' : 'Nothing selected.' })); return; }
    const d = R.detail, rows = d ? d.rows : [];
    const facts = B.h('dl', { class: 'led' }, B.h('dt', { text: 'Rows' }), B.h('dd', { class: 'n', text: String(g.n) }), B.h('dt', { text: 'Total' }), B.h('dd', { class: 'n', text: B.usd(Math.abs(g.total_cents)) }),
      B.h('dt', { text: 'Dates' }), B.h('dd', { class: 'n', text: g.first === g.last ? g.first : `${g.first} to ${g.last}` }),
      B.h('dt', { text: 'Accounts' }), B.h('dd', { class: 'n', text: Array.from(new Set(rows.map((r) => r.account))).join(', ') }));
    const undoBtn = B.h('button', { class: 'btn sec', type: 'button', id: 'undo-btn', disabled: !(B.state.meta && B.state.meta.can_undo), onclick: () => B.undo(reloadAll) }, 'Undo last');
    if (g.held) {
      const shown = rows.slice(0, 12);
      B.set(inspectorBox, B.h('h2', { text: g.key }), facts,
        B.h('p', { class: 'note' }, 'Held for manual review: each row needs its own decision, because ', g.key === 'CHECK' || /CHECK/.test(g.key) ? 'a check number says nothing about who was paid.' : 'this merchant covers unrelated payments.'),
        B.h('div', { class: 'tw' }, B.h('table', {}, B.h('tbody', {}, shown.map((r) => B.h('tr', {}, B.h('td', { class: 'mono', text: r.txn_date }), B.h('td', { class: 'n', text: B.usd(r.amount_cents) }),
          B.h('td', {}, B.h('select', { 'aria-label': `Category for ${r.txn_date} ${B.usd(r.amount_cents)}`, onchange: (e) => setRow(r.id, e.target.value) }, B.catOptions(meta).map(([v, n]) => B.h('option', { value: v }, v ? n : 'Choose…'))))))))),
        rows.length > shown.length ? B.h('p', { class: 'hint', text: `${rows.length - shown.length} more rows appear as you finish these.` }) : null, undoBtn);
      return;
    }
    catInput = B.h('input', { type: 'text', id: 'cat-input', role: 'combobox', 'aria-expanded': 'true', 'aria-controls': 'cat-list', 'aria-autocomplete': 'list', autocomplete: 'off',
      placeholder: g.suggested ? `Enter accepts ${g.suggested}` : 'Type to find a category', value: R.catFilter,
      oninput: (e) => { R.catFilter = e.target.value; R.active = catList().length ? 0 : -1; paintList(); clearTimeout(ruleTimer); ruleTimer = setTimeout(refreshRule, 200); },
      onkeydown: (e) => {
        const n = Math.min(catList().length, 40);
        if (e.key === 'ArrowDown') { e.preventDefault(); R.active = Math.min(n - 1, R.active + 1); paintList(); clearTimeout(ruleTimer); ruleTimer = setTimeout(refreshRule, 150); }
        else if (e.key === 'ArrowUp') { e.preventDefault(); R.active = Math.max(0, R.active - 1); paintList(); clearTimeout(ruleTimer); ruleTimer = setTimeout(refreshRule, 150); }
        else if (e.key === 'Enter') { e.preventDefault(); apply(); }
        else if (e.key === 'Escape') { catInput.blur(); }
      } });
    els.list = B.h('ul', { class: 'listbox', id: 'cat-list', role: 'listbox', 'aria-label': 'Categories' });
    els.ruleLine = B.h('p', { class: 'hint', 'aria-live': 'polite' });
    els.pattern = B.h('input', { type: 'text', id: 'rule-pattern', value: R.pattern, 'aria-label': 'Rule pattern', disabled: !R.save,
      oninput: (e) => { R.pattern = e.target.value; R.touched = true; clearTimeout(ruleTimer); ruleTimer = setTimeout(refreshRule, 300); } });
    els.apply = B.h('button', { class: 'btn lg', type: 'button', onclick: () => apply() }, 'Choose a category');
    const sample = rows.slice(0, 4);
    B.set(inspectorBox, B.h('h2', { text: g.key }), facts,
      g.note ? B.h('p', { class: 'hint', text: 'Suggested: ' + g.note + '. Nothing is applied until you confirm.' }) : null,
      B.h('div', { class: 'field' }, B.h('label', { for: 'cat-input', text: 'Category' }), B.h('div', { class: 'combo' }, catInput, els.list)),
      B.h('p', {}, B.h('label', { class: 'lbl' }, B.h('input', { type: 'checkbox', id: 'save-rule', checked: R.save, onchange: (e) => { R.save = e.target.checked; els.pattern.disabled = !R.save; } }), 'Save as a rule')),
      B.h('div', { class: 'field' }, B.h('label', { for: 'rule-pattern', text: 'Rule pattern (text the merchant contains)' }), els.pattern, els.ruleLine),
      B.h('div', { class: 'ctl-row' }, els.apply, B.h('button', { class: 'btn sec', type: 'button', onclick: () => skip() }, 'Skip'), undoBtn),
      B.h('div', {}, B.h('h2', { text: 'Sample rows' }), B.h('div', { class: 'tw' }, B.h('table', {}, B.h('tbody', {}, sample.map((r) => B.h('tr', {}, B.h('td', { class: 'mono', text: r.txn_date }), B.h('td', { text: r.account }), B.h('td', { class: 'n', text: B.usd(r.amount_cents) }), B.h('td', { class: 'wrap', text: r.description.slice(0, 60) }))))))));
    paintList(); paintRule();
  }

  /* ---- actions ---- */
  async function reloadAll() { await loadQueue(); await loadDetail(); paintQueue(); paintInspector(); B.refreshMeta(); }
  async function apply() {
    const g = cur(), cat = chosen();
    if (!g || g.held) return;
    if (!cat) { B.toast('Choose a category first.', { bad: true }); return; }
    if (R.busy) return;
    R.busy = true;
    clearTimeout(ruleTimer);                             // a pending preview would ask about a merchant that is about to be gone
    try {
      const idx = R.groups.findIndex((x) => x.key === g.key);
      const r = await B.api('/api/review/resolve', { json: { key: g.key, category: cat, save_rule: R.save, pattern: R.save ? R.pattern : null } });
      R.groups = R.groups.filter((x) => x.key !== g.key);
      await loadQueue();
      R.sel = (R.groups[Math.min(idx, R.groups.length - 1)] || {}).key || null;
      await loadDetail(); paintQueue(); paintInspector();
      await B.refreshMeta();
      B.toast(`Categorised ${B.plural(r.rows_set, 'row')} as ${r.category}.` + (r.rule_created ? ` Rule saved for “${r.pattern}”` + (r.also_categorised ? `, which also placed ${B.plural(r.also_categorised, 'other row')}.` : '.') : ''), { action: B.undoAction(reloadAll) });
      focusCat();
    } catch (e) { B.toast(e.message, { bad: true }); }
    R.busy = false;
  }
  async function setRow(id, category) {
    if (!category) return;
    try {
      await B.api('/api/transactions/category', { json: { ids: [id], category } });
      R.detail.rows = R.detail.rows.filter((r) => r.id !== id);
      B.toast(`Set to ${category}.`, { action: B.undoAction(reloadAll) });
      await loadQueue(); if (R.sel && !cur()) R.sel = (R.groups[0] || {}).key || null;
      await loadDetail(); paintQueue(); paintInspector(); B.refreshMeta();
    } catch (e) { B.toast(e.message, { bad: true }); }
  }
  function skip() { move(1); }

  /* ---- keyboard ---- */
  const onKey = (e) => {
    const t = e.target, typing = t && (t.tagName === 'INPUT' || t.tagName === 'TEXTAREA' || t.tagName === 'SELECT');
    if (typing || e.metaKey || e.ctrlKey || e.altKey) return;
    if (e.key === 'j' || e.key === 'ArrowDown') { e.preventDefault(); move(1); }
    else if (e.key === 'k' || e.key === 'ArrowUp') { e.preventDefault(); move(-1); }
    else if (e.key === '/' || e.key === 'c') { e.preventDefault(); focusCat(); }
    else if (e.key === 's') skip();
    else if (e.key === 'u') B.undo(reloadAll);
  };
  document.addEventListener('keydown', onKey);
  B.cleanup = () => { document.removeEventListener('keydown', onKey); clearTimeout(ruleTimer); clearTimeout(filterTimer); };

  await loadQueue(); await loadDetail();
  page.append(B.h('h1', { text: 'Review' }), B.h('p', { class: 'sub', id: 'review-sub' }), B.h('div', { class: 'two' }, queueBox, inspectorBox));
  paintQueue(); paintInspector();
  return page;
};

/* ================================================================ import */
B.views.import = async function () {
  const page = B.h('div', {}), out = B.h('div', {}), hist = B.h('div', {});
  let file = null;
  const lines = (arr, cls) => (arr && arr.length ? B.h('ul', { class: cls || '' }, arr.map((t) => B.h('li', { text: t }))) : null);

  const drop = B.h('label', { class: 'drop' }, B.h('strong', { text: 'Choose a CSV file, or drop it here' }),
    B.h('span', { text: 'Bank and card exports both work. Nothing leaves your computer.' }),
    B.h('input', { type: 'file', accept: '.csv,text/csv', id: 'file-input', onchange: (e) => { const f = e.target.files[0]; e.target.value = ''; if (f) start(f); } }));   // reset so the same file can be chosen again
  ['dragover', 'dragenter'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.add('over'); }));
  ['dragleave', 'drop'].forEach((ev) => drop.addEventListener(ev, (e) => { e.preventDefault(); drop.classList.remove('over'); }));
  drop.addEventListener('drop', (e) => { const f = e.dataTransfer && e.dataTransfer.files[0]; if (f) start(f); });

  async function start(f) {
    file = f; out.replaceChildren(B.skeleton(2));
    try { show(await B.api('/api/import/upload' + B.qs({ filename: f.name }), { raw: await f.arrayBuffer() })); }
    catch (e) { out.replaceChildren(B.errorCard(e)); }
  }
  async function recheck(id) {
    out.replaceChildren(B.skeleton(2));
    try { show(await B.api('/api/import/preview' + B.qs({ id, filename: file ? file.name : '' }))); } catch (e) { out.replaceChildren(B.errorCard(e)); }
  }

  function show(r) {
    if (r.status === 'no_profile') return showNoProfile(r);
    if (r.status === 'blocked') {
      return out.replaceChildren(B.h('div', { class: 'card', role: 'alert' }, B.h('h2', { text: `${r.filename}: this file was not imported` }), B.h('p', { class: 'err', text: 'It did not pass the safety checks, so nothing was written.' }),
        lines(r.errors, 'err'), lines((r.row_errors || []).map((x) => `Line ${x.line}: ${x.message}`)), lines(r.warnings),
        B.h('p', { class: 'hint', text: `Profile: ${r.profile} (version ${r.profile_version})` })));
    }
    const names = {}, fields = [];
    r.accounts.forEach((a) => {
      if (!a.needs_name) return;
      const dl = a.existing_names.length ? B.h('datalist', { id: 'dl-' + a.key }, a.existing_names.map((n) => B.h('option', { value: n }))) : null;
      const input = B.h('input', { type: 'text', id: 'name-' + a.key, list: dl ? 'dl-' + a.key : null, autocomplete: 'off', oninput: (e) => { names[a.key] = e.target.value.trim(); sync(); } });
      fields.push(B.h('div', { class: 'field' }, B.h('label', { for: 'name-' + a.key, text: `What do you call ${a.label.replace(' (new - needs a name)', '')}?` }),
        input, dl, B.h('span', { class: 'hint', text: `${B.plural(a.rows, 'row')} in this file. You only need to name a card once.` })));
    });
    const go = B.h('button', { class: 'btn lg', type: 'button', onclick: commit }, `Import ${B.plural(r.dedupe.new, 'new row')}`);
    const sync = () => { go.disabled = r.dedupe.new === 0 || r.accounts.some((a) => a.needs_name && !names[a.key]); };
    async function commit() {
      go.disabled = true; go.textContent = 'Importing…';
      try {
        const done = await B.api('/api/import/commit', { json: { id: r.id, names, filename: r.filename } });
        await B.refreshMeta(); const c = done.categorisation;
        out.replaceChildren(B.h('div', { class: 'card' }, B.h('h2', { text: `Imported ${B.plural(done.added, 'new row')}` }),
          B.h('p', { text: done.duplicates ? `${B.plural(done.duplicates, 'duplicate')} skipped.` : 'No duplicates.' }),
          B.h('dl', { class: 'led' }, B.h('dt', { text: 'Categorised by your rules' }), B.h('dd', { class: 'n', text: String(c.by_rules + c.fuzzy) }),
            B.h('dt', { text: 'With a suggestion waiting' }), B.h('dd', { class: 'n', text: String(c.suggested) }), B.h('dt', { text: 'Held for manual review' }), B.h('dd', { class: 'n', text: String(c.held) }),
            B.h('dt', { class: 'tl', text: 'Still need a category' }), B.h('dd', { class: 'n tl', text: String(c.unresolved) })),
          B.h('div', { class: 'ctl-row' }, B.h('a', { class: 'btn', href: '#/review' }, 'Go to Review'), B.h('a', { class: 'btn sec', href: '#/dashboard' }, 'See the dashboard'),
            B.h('button', { class: 'btn sec', type: 'button', onclick: () => { out.replaceChildren(); loadHist(); } }, 'Import another file'))));
        loadHist();
      } catch (e) { B.toast(e.message, { bad: true }); go.textContent = `Import ${B.plural(r.dedupe.new, 'new row')}`; sync(); }
    }
    sync();
    out.replaceChildren(B.h('div', { class: 'card' }, B.h('h2', { text: r.filename }),
      B.h('p', { text: `Recognised as ${r.profile}. ${B.plural(r.rows, 'row')}, ${r.first} to ${r.last}. ${B.usd(r.out_cents)} out, ${B.usd(r.in_cents)} in.` }),
      r.already_imported ? B.h('p', { class: 'warn', text: `This exact file was already imported on ${r.already_imported.at}. Duplicates are skipped automatically.` }) : null,
      B.h('dl', { class: 'led' }, B.h('dt', { text: 'New rows' }), B.h('dd', { class: 'n', text: String(r.dedupe.new) }), B.h('dt', { text: 'Already in your database' }), B.h('dd', { class: 'n', text: String(r.dedupe.existing) }),
        B.h('dt', { text: 'Repeated within the file' }), B.h('dd', { class: 'n', text: String(r.dedupe.repeated_in_file) })),
      lines(r.warnings, 'warn'), lines(r.info), fields,
      B.h('h2', { text: 'First rows, as understood' }),
      B.h('div', { class: 'tw' }, B.h('table', {}, B.h('thead', {}, B.h('tr', {}, ['Date', 'Account'].map((t) => B.h('th', { text: t })), B.h('th', { class: 'n', text: 'Amount' }), B.h('th', { text: 'Description' }), B.h('th', { text: 'Merchant key' }))),
        B.h('tbody', {}, r.preview.map((p) => B.h('tr', {}, B.h('td', { class: 'mono', text: p.date }), B.h('td', { text: p.account }), B.h('td', { class: 'n', text: B.usd(p.amount_cents) }), B.h('td', { class: 'wrap', text: p.description }), B.h('td', { class: 'wrap', text: p.merchant_key })))))),
      B.h('div', { class: 'ctl-row' }, go)));
  }

  function showNoProfile(r) {
    const slug = (file ? file.name : 'new-format').toLowerCase().replace(/\.csv$/, '').replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 30) || 'new-format';
    const nameIn = B.h('input', { type: 'text', id: 'profile-name', value: slug }), area = B.h('div', {});
    const draft = async () => {
      try {
        const d = await B.api('/api/import/draft', { json: { id: r.id, name: nameIn.value.trim(), filename: r.filename } });
        const ta = B.h('textarea', { id: 'profile-toml', 'aria-label': 'Profile text', spellcheck: 'false' }); ta.value = d.toml;
        B.set(area, B.h('h2', { text: 'Review the draft' }), lines(d.notes), ta,
          B.h('div', { class: 'ctl-row' }, B.h('button', { class: 'btn', type: 'button', onclick: async () => {
            try { await B.api('/api/import/profile', { json: { name: d.name, toml: ta.value } }); B.toast('Profile saved.'); recheck(r.id); } catch (e) { B.toast(e.message, { bad: true }); }
          } }, 'Save profile and check again')));
      } catch (e) { B.toast(e.message, { bad: true }); }
    };
    out.replaceChildren(B.h('div', { class: 'card' }, B.h('h2', { text: `${r.filename}: format not recognised` }),
      B.h('p', { text: 'No saved profile matches the columns in this file. That usually means a new bank or card. I can draft a profile from the column names and values, and you check it before anything is imported.' }),
      r.near_misses.length ? B.h('p', { class: 'hint', text: 'Closest: ' + r.near_misses.map((n) => `${n.profile} (${Math.round(n.score * 100)}%)`).join(', ') }) : null,
      B.h('p', { class: 'hint', text: 'Columns found: ' + r.headers.join(', ') }),
      B.h('div', { class: 'field' }, B.h('label', { for: 'profile-name', text: 'Name for the new profile' }), nameIn),
      B.h('div', { class: 'ctl-row' }, B.h('button', { class: 'btn', type: 'button', onclick: draft }, 'Draft a profile')), area));
  }

  async function loadHist() {
    try {
      const h = await B.api('/api/imports');
      hist.replaceChildren(B.h('h2', { text: 'Import history' }), h.imports.length ? B.h('div', { class: 'tw' }, B.h('table', {}, B.h('thead', {}, B.h('tr', {}, ['When', 'File', 'Profile'].map((t) => B.h('th', { text: t })), B.h('th', { class: 'n', text: 'Added' }), B.h('th', { class: 'n', text: 'Duplicates' }))),
        B.h('tbody', {}, h.imports.map((i) => B.h('tr', {}, B.h('td', { class: 'mono', text: i.imported_at }), B.h('td', { class: 'wrap', text: i.file_name }), B.h('td', { text: `${i.profile} v${i.profile_version}` }), B.h('td', { class: 'n', text: String(i.rows_added) }), B.h('td', { class: 'n', text: String(i.rows_duplicate) })))))) : B.h('p', { text: 'Nothing imported yet.' }));
    } catch (e) { hist.replaceChildren(B.errorCard(e, loadHist)); }
  }
  page.append(B.h('h1', { text: 'Import' }), B.h('p', { class: 'sub', text: 'Add a bank or card export. You preview exactly what will happen before anything is written.' }), drop, B.h('div', { style: { height: '16px' } }), out, B.h('div', { style: { height: '24px' } }), hist);
  loadHist();
  return page;
};
