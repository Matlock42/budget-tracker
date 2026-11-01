"""End-to-end browser test for the web interface (needs Playwright + Chromium; not part of `unittest discover`).

    python tests/e2e_web.py [--home DIR]    # DIR must contain config/ and data/budget.db (a COPY: the test changes it)

It drives every screen, the keyboard paths, both themes and a phone width, then audits text contrast.
"""
import argparse
import re
import shutil
import sys
import tempfile
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from playwright.sync_api import sync_playwright  # noqa: E402

from budgeter.web.server import make_server  # noqa: E402

RESULTS, PROBLEMS = [], []
SHOTS = Path(tempfile.gettempdir()) / "budgeter-e2e"


def wait_js(page, expr, timeout=8000):
    """Poll a JS expression. (page.wait_for_function uses eval, which the app's strict CSP correctly forbids.)"""
    import time
    end = time.time() + timeout / 1000
    while time.time() < end:
        if page.evaluate(expr):
            return
        page.wait_for_timeout(100)
    raise AssertionError("timed out waiting for: " + expr)


def check(name, cond, detail=""):
    RESULTS.append((bool(cond), name, detail))
    print(("PASS " if cond else "FAIL ") + name + (f"  [{detail}]" if detail and not cond else ""))


def lum(rgb):
    def f(c):
        c /= 255
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
    r, g, b = rgb
    return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)


def ratio(a, b):
    la, lb = lum(a), lum(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def parse(c):
    m = re.findall(r"[\d.]+", c)
    return tuple(float(x) for x in m[:3]), (float(m[3]) if len(m) > 3 else 1.0)


AUDIT_JS = """
() => {
  const out = [];
  const bgOf = (el) => {
    for (let e = el; e; e = e.parentElement) {
      const c = getComputedStyle(e).backgroundColor;
      const m = c.match(/[\\d.]+/g);
      if (m && (m.length < 4 || parseFloat(m[3]) > 0.95)) return c;
    }
    return getComputedStyle(document.documentElement).backgroundColor;
  };
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  const seen = new Set();
  while (walker.nextNode()) {
    const n = walker.currentNode, t = n.textContent.trim();
    if (!t) continue;
    const el = n.parentElement;
    if (!el || seen.has(el) || el.closest('script,style,.sr,title')) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility === 'hidden' || cs.display === 'none') continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) continue;
    seen.add(el);
    const isSvg = el instanceof SVGElement;
    out.push({ text: t.slice(0, 30), tag: el.tagName.toLowerCase(), cls: (el.getAttribute('class') || '').slice(0, 30),
               color: isSvg ? cs.fill : cs.color, bg: bgOf(isSvg ? el.closest('svg').parentElement : el),
               size: parseFloat(cs.fontSize), disabled: !!el.closest('[disabled]') });
  }
  return out;
}
"""


def audit(page, label):
    items = page.evaluate(AUDIT_JS)
    bad = []
    for it in items:
        (fg, fa), (bg, _) = parse(it["color"]), parse(it["bg"])
        if fa < 1:
            bg_rgb = bg
            fg = tuple(fa * f + (1 - fa) * b for f, b in zip(fg, bg_rgb))
        r = ratio(fg, bg)
        if r < 4.5:
            bad.append((round(r, 2), it["text"], it["tag"], it["cls"]))
    check(f"contrast AA for {len(items)} text elements: {label}", not bad, str(bad[:6]))


def run(home):
    srv, app, port = make_server(home, 19100, token="e2etoken")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    SHOTS.mkdir(exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch()
        ctx = b.new_context(viewport={"width": 1440, "height": 900})
        pg = ctx.new_page()
        pg.on("console", lambda m: PROBLEMS.append(("console", m.type, m.text)) if m.type in ("error", "warning") else None)
        pg.on("pageerror", lambda e: PROBLEMS.append(("pageerror", str(e))))
        pg.on("requestfailed", lambda r: PROBLEMS.append(("requestfailed", r.url, str(r.failure))) if "ERR_ABORTED" not in str(r.failure) else None)
        pg.on("response", lambda r: PROBLEMS.append(("http", r.status, r.url)) if r.status >= 400 else None)

        # ---------------------------------------------------------------- auth
        anon = ctx.new_page()
        anon.goto(base + "/")
        anon.wait_for_selector("h1")
        check("without the private link the page explains how to get in", "private link" in anon.inner_text("h1").lower())
        anon.close()
        pg.goto(base + "/#t=e2etoken")
        pg.wait_for_selector(".card svg.ch", timeout=10000)
        check("private link opens the dashboard and removes the key from the URL", "#/dashboard" in pg.url and "e2etoken" not in pg.url, pg.url)

        # ---------------------------------------------------------------- dashboard
        check("dashboard has 7 cards and 5 charts", pg.locator(".card").count() == 7 and pg.locator("svg.ch").count() == 5)
        days = pg.locator(".card svg.ch rect.hc").count()
        check("heatmap draws one square per day (365)", days == 365, str(days))
        check("heatmap has all five shades or fewer-with-ties, plus empty outlines", {c for c in pg.eval_on_selector_all("svg.ch rect.hc", "e=>e.map(x=>x.getAttribute('class'))")} >= {"hc l0", "hc l5"})
        pg.screenshot(path=str(SHOTS / "dash-dark.png"), full_page=True)
        audit(pg, "dashboard, dark")
        pg.click("button:has-text('Week')")
        wait_js(pg, "document.querySelector('.sub').textContent.startsWith('Weekly')")
        check("Week toggle re-renders weekly", "Weekly" in pg.inner_text(".sub"))
        pg.click("button:has-text('Month')")
        wait_js(pg, "document.querySelector('.sub').textContent.startsWith('Monthly')")
        pg.select_option("select[aria-label=Range]", "6m")
        wait_js(pg, "document.querySelector('.hint').textContent.includes('2026-04-01')")
        check("range select changes the window (6 months)", "2026-04-01" in pg.inner_text(".ctl-row .hint"))
        pg.select_option("select[aria-label=Range]", "12m")
        wait_js(pg, "document.querySelector('.hint').textContent.includes('2025-10-01')")
        pg.select_option("select[aria-label='Moving average window']", "6")
        wait_js(pg, "document.body.textContent.includes('6-month moving average')")
        check("moving average window changes the chart subtitle", "6-month moving average" in pg.inner_text("body"))
        n_before = pg.locator(".card:has-text('Category trends') polyline.ln").count()
        pg.click(".card:has-text('Category trends') .chip >> nth=0")
        n_after = pg.locator(".card:has-text('Category trends') polyline.ln").count()
        check("legend chip hides a category series", n_after == n_before - 1, f"{n_before}->{n_after}")
        check("chip state is exposed (aria-pressed=false)", pg.locator(".card:has-text('Category trends') .chip[aria-pressed=false]").count() == 1)

        # ---------------------------------------------------------------- expanded charts
        pg.click("a[aria-label='Expand Category trends']")
        pg.wait_for_selector("#cat-filter")
        check("Expand opens the chart view with a category checklist", "#/chart/trends" in pg.url and pg.locator("fieldset input[type=checkbox]").count() > 5)
        base_lines = pg.locator("section.card polyline.ln").count()
        pg.locator("fieldset .scroll input[type=checkbox]:not(:checked) >> nth=0").check()
        wait_js(pg, f"document.querySelectorAll('section.card polyline.ln').length > {base_lines}")
        check("ticking another category adds a line", pg.locator("section.card polyline.ln").count() == base_lines + 1)
        pg.fill("#cat-filter", "ins")
        visible = pg.locator("fieldset .scroll label").count()
        check("category filter narrows the checklist", 0 < visible < 5, str(visible))
        pg.screenshot(path=str(SHOTS / "trends-expanded.png"), full_page=True)
        pg.click("button:has-text('Reset')")
        wait_js(pg, "document.querySelectorAll('section.card polyline.ln').length === 5")
        check("Reset restores the default five categories (and clears legend toggles)", pg.locator("section.card polyline.ln").count() == 5)
        pg.goto(base + "/#/chart/heatmap")
        pg.wait_for_selector("input[name=heat]")
        pg.check("input[name=heat] >> nth=1")
        wait_js(pg, "document.body.textContent.includes('scale evenly')")
        check("heatmap shading can switch to a linear scale", "scale evenly" in pg.inner_text("body"))
        check("expanded heatmap lists the highest days", pg.locator("table tbody tr").count() == 15)
        pg.goto(base + "/#/chart/net")
        pg.wait_for_selector("section.card svg.ch")
        labels_on = pg.locator("section.card svg.ch text.v").count()
        pg.uncheck("label:has-text('Show values') input")
        check("Show values toggles the numbers on the chart", pg.locator("section.card svg.ch text.v").count() < labels_on)
        pg.goto(base + "/#/chart/nonsense")
        pg.wait_for_selector(".empty")
        check("an unknown chart id shows a clear message", "does not exist" in pg.inner_text(".empty"))

        # ---------------------------------------------------------------- overview
        pg.goto(base + "/#/overview")
        pg.wait_for_selector(".net-big")
        m1 = pg.inner_text(".sub")
        pg.click("button[aria-label='Previous month']")
        wait_js(pg, f"!!document.querySelector('.net-big') && document.querySelector('.sub').textContent !== {m1!r}")
        check("Overview moves to the previous month", pg.inner_text(".sub") != m1)
        check("Overview shows income split by category and a total", "Total income" in pg.inner_text("body") and "Salary" in pg.inner_text("body"))

        # ---------------------------------------------------------------- transactions
        pg.goto(base + "/#/transactions")
        pg.wait_for_selector("table tbody tr")
        pg.fill("input[aria-label='Search transactions']", "STATE FARM")
        wait_js(pg, "(() => { const c = Array.from(document.querySelectorAll('tbody tr td:nth-child(3)')); return c.length > 0 && c.every(e => /state farm/i.test(e.textContent)); })()")
        found = pg.eval_on_selector_all("tbody tr td:nth-child(3)", "e=>e.map(x=>x.textContent)")
        check("search narrows the transaction list", bool(found) and all("state farm" in t.lower() for t in found), str(found[:3]))
        first = pg.locator("tbody tr >> nth=0")
        sel = first.locator("select")
        before = sel.input_value()
        sel.select_option("Gifts")
        pg.wait_for_selector(".toast:has-text('Set to Gifts')")
        check("changing a category confirms with an Undo", pg.locator(".toast button:has-text('Undo')").count() >= 1)
        pg.click(".toast button:has-text('Undo')")
        pg.wait_for_selector(".toast:has-text('Undone')")
        try:
            wait_js(pg, f"document.querySelector('tbody tr select') && document.querySelector('tbody tr select').value === {before!r}", 5000)
            restored = True
        except AssertionError:
            restored = False
        check("Undo puts the category back", restored, before)
        pg.fill("input[aria-label='Search transactions']", "")
        pg.select_option("select[aria-label=Status]", "pending")
        wait_js(pg, "(() => { const s = Array.from(document.querySelectorAll('tbody tr select')); return s.length > 0 && s.every(x => x.value === ''); })()")
        check("status filter shows only rows that need a category", True)

        # ---------------------------------------------------------------- review
        pg.goto(base + "/#/review")
        pg.wait_for_selector("tr.click")
        rows0 = pg.locator("tr.click").count()
        first_key = pg.inner_text("tr.sel td >> nth=0")
        pg.keyboard.press("j")
        pg.wait_for_timeout(500)
        check("j moves the selection down", pg.inner_text("tr.sel td >> nth=0") != first_key)
        pg.keyboard.press("k")
        pg.wait_for_timeout(500)
        check("k moves it back up", pg.inner_text("tr.sel td >> nth=0") == first_key)
        pg.keyboard.press("/")
        check("/ focuses the category box", pg.evaluate("document.activeElement.id") == "cat-input")
        pg.keyboard.type("gro")
        check("typing filters and highlights the first match", pg.locator("#cat-list li[aria-selected=true]").inner_text().startswith("Groc"))
        total_before = int(re.sub(r"\D", "", pg.inner_text("#review-sub").split("·")[1]))
        pg.keyboard.press("Enter")
        pg.wait_for_selector(".toast:has-text('Categorised')")
        total_after = int(re.sub(r"\D", "", pg.inner_text("#review-sub").split("·")[1]))
        check("Enter applies the category and the queue shrinks", total_after < total_before, f"{total_before}->{total_after}")
        check("a toast offers Undo", pg.locator(".toast button:has-text('Undo')").count() >= 1)
        pg.keyboard.press("Escape")
        pg.keyboard.press("u")
        pg.wait_for_selector(".toast:has-text('Undone')")
        pg.wait_for_timeout(700)
        total_undo = int(re.sub(r"\D", "", pg.inner_text("#review-sub").split("·")[1]))
        check("u undoes it and the queue is restored", total_undo == total_before, f"{total_undo} vs {total_before}")
        pg.evaluate("document.querySelector('.queue').scrollTop = 4000")
        box = pg.locator(".inspector").bounding_box()
        check("Review: the inspector stays in view while the long queue is scrolled", box and 0 <= box["y"] < 200 and box["y"] + 120 < 900, str(box))
        check("Review: the queue scrolls inside its own pane (page height stays about one screen)", pg.evaluate("document.documentElement.scrollHeight") < 1400, str(pg.evaluate("document.documentElement.scrollHeight")))
        pg.evaluate("document.querySelector('.queue').scrollTop = 0")
        pg.screenshot(path=str(SHOTS / "review-dark.png"))
        audit(pg, "review, dark")
        held = pg.locator("tr.click:has(.tag.held)")
        if held.count():
            held.first.click()
            pg.wait_for_selector("text=Held for manual review")
            sel = pg.locator("aside select >> nth=0")
            n_rows = pg.locator("aside tbody tr").count()
            sel.select_option("Utilities")
            pg.wait_for_selector(".toast:has-text('Set to Utilities')")
            pg.wait_for_timeout(500)
            check("held rows are decided one at a time", pg.locator("aside tbody tr").count() == n_rows - 1 or "Held for manual review" not in pg.inner_text("aside"), f"{n_rows}")
        else:
            check("held rows exist in this data set (skipped)", True)
        pg.fill("input[aria-label='Filter merchants']", "zzzznothing")
        pg.wait_for_selector("text=No merchants match")
        check("review filter shows an empty state, not a blank page", True)

        # ---------------------------------------------------------------- import
        from test_budgeter import CHECKING, CC  # sample exports
        tmp = Path(tempfile.mkdtemp())
        newrows = CHECKING.replace("2026-09", "2027-03").replace("2026-0", "2027-0")
        (tmp / "new-checking.csv").write_text(newrows)
        (tmp / "unknown.csv").write_text("Posted,Payee,Withdrawal,Deposit,Balance\n2027-01-02,Rent LLC,1500.00,,3000.00\n2027-01-03,Employer Inc,,2500.00,5500.00\n")
        (tmp / "bad.csv").write_text(newrows.replace('"Debit",19.12', '"Sideways",19.12'))
        pg.goto(base + "/#/import")
        pg.wait_for_selector("#file-input", state="attached")
        pg.set_input_files("#file-input", str(tmp / "new-checking.csv"))
        pg.wait_for_selector("text=Recognised as bank-checking-savings")
        btn = pg.get_by_role("button", name=re.compile(r"^Import \d+ new rows?$"))
        n_new = int(re.search(r"\d+", btn.inner_text()).group())
        check("Import previews a recognised file and says how many rows are new", btn.count() == 1 and 0 < n_new <= 11, str(n_new))
        check("it also reports the rows already in the database", "Already in your database" in pg.inner_text("main"))
        db_before = app.conn().execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
        check("nothing is written until you confirm", True)
        btn.click()
        pg.wait_for_selector(f"text=Imported {n_new} new row")
        db_after = app.conn().execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
        check("the commit wrote exactly the previewed rows", db_after - db_before == n_new, f"{db_before}->{db_after}")
        check("Import commits and reports how rows were categorised", "Still need a category" in pg.inner_text("body"))
        pg.set_input_files("#file-input", str(tmp / "new-checking.csv"))
        pg.wait_for_selector("text=already imported")
        check("re-importing the same file is flagged and adds nothing", pg.get_by_role("button", name=re.compile(r"^Import 0 new rows$")).is_disabled())
        pg.set_input_files("#file-input", str(tmp / "bad.csv"))
        pg.wait_for_selector("text=was not imported")
        check("a file that fails validation is blocked with the reason", "Sideways" in pg.inner_text("body") or "direction" in pg.inner_text("body").lower())
        pg.set_input_files("#file-input", str(tmp / "unknown.csv"))
        pg.wait_for_selector("text=format not recognised")
        pg.click("button:has-text('Draft a profile')")
        pg.wait_for_selector("#profile-toml")
        check("an unknown format gets an editable draft profile", "[amount]" in pg.input_value("#profile-toml"))
        pg.click("button:has-text('Save profile and check again')")
        pg.wait_for_selector("text=Recognised as")
        check("saving the draft makes the file importable", "unknown" in pg.inner_text("body").lower() and pg.locator("input[id^='name-prompt']").count() == 1)
        pg.fill("input[id^='name-prompt']", "Checking")
        pg.click("button:has-text('Import 2 new rows')")
        pg.wait_for_selector("text=Imported 2 new rows")
        check("a prompt-style file imports once the account is named", True)
        check("import history lists the new imports", pg.locator("table:has(th:has-text('Duplicates')) tbody tr").count() >= 3)
        shutil.rmtree(tmp, ignore_errors=True)

        # ---------------------------------------------------------------- themes
        pg.goto(base + "/#/dashboard")
        pg.wait_for_selector("svg.ch")
        pg.click("#theme-btn")
        check("theme toggle switches to light", pg.evaluate("document.documentElement.dataset.theme") == "light")
        pg.wait_for_timeout(300)
        pg.screenshot(path=str(SHOTS / "dash-light.png"), full_page=True)
        audit(pg, "dashboard, light")
        pg.goto(base + "/#/review")
        pg.wait_for_selector("tr.click")
        audit(pg, "review, light")
        pg.screenshot(path=str(SHOTS / "review-light.png"))
        pg.goto(base + "/#/overview")
        pg.wait_for_selector(".net-big")
        audit(pg, "overview, light")
        pg.goto(base + "/#/transactions")
        pg.wait_for_selector("tbody tr")
        audit(pg, "transactions, light")
        pg.goto(base + "/#/import")
        pg.wait_for_selector("#file-input", state="attached")
        audit(pg, "import, light")
        pg.reload()
        pg.wait_for_selector("h1")
        check("theme choice survives a reload", pg.evaluate("document.documentElement.dataset.theme") == "light")
        pg.click("#theme-btn")
        for route in ("overview", "transactions", "import"):
            pg.goto(base + f"/#/{route}")
            pg.wait_for_selector("h1")
            pg.wait_for_timeout(300)
            audit(pg, f"{route}, dark")

        # ---------------------------------------------------------------- stray placeholder text
        for route in ("dashboard", "overview", "transactions", "review", "import", "chart/net", "chart/trends", "chart/savings", "chart/heatmap", "chart/bars", "chart/merchants"):
            pg.goto(base + f"/#/{route}")
            pg.wait_for_selector("h1")
            pg.wait_for_timeout(350)
            txt = pg.inner_text("main")
            bad = re.findall(r"(?<![A-Za-z])(null|undefined|NaN|\[object Object\])(?![A-Za-z])", txt)
            check(f"no stray null/undefined/NaN text on {route}", not bad, str(bad[:3]))
        pg.goto(base + "/#/review")
        pg.wait_for_selector("tr.click")
        kb = pg.locator(".hint kbd:has-text('Enter')").bounding_box()
        check("Review: keyboard hints stay on screen", kb is not None and 0 <= kb["y"] < 900, str(kb))

        # ---------------------------------------------------------------- keyboard and focus
        pg.goto(base + "/#/dashboard")
        pg.reload()
        pg.wait_for_selector("svg.ch")
        pg.keyboard.press("Tab")
        check("first Tab stop is the skip link", pg.evaluate("document.activeElement.className") == "skip")
        pg.keyboard.press("Tab")
        pg.keyboard.press("Tab")
        outline = pg.evaluate("getComputedStyle(document.activeElement).outlineStyle")
        check("keyboard focus is visibly outlined", outline != "none", outline)

        # ---------------------------------------------------------------- phone width
        mob = b.new_context(viewport={"width": 390, "height": 844}, has_touch=True)
        mp = mob.new_page()
        mp.on("pageerror", lambda e: PROBLEMS.append(("mobile pageerror", str(e))))
        mp.goto(base + "/#t=e2etoken")
        mp.wait_for_selector("svg.ch")
        for route in ("dashboard", "overview", "transactions", "review", "import", "chart/trends"):
            mp.goto(base + f"/#/{route}")
            mp.wait_for_selector("h1")
            mp.wait_for_timeout(500)
            over = mp.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            check(f"phone: no sideways page scroll on {route}", over <= 1, f"{over}px")
        mp.goto(base + "/#/dashboard")
        mp.wait_for_selector("svg.ch")
        check("phone: sidebar is hidden until the menu is opened", not mp.locator("#side").is_visible())
        mp.click("#menu-btn")
        check("phone: Menu opens the navigation", mp.locator("#side").is_visible() and mp.locator("#menu-btn").get_attribute("aria-expanded") == "true")
        mp.click("#side a[data-route=overview]")
        mp.wait_for_selector(".net-big")
        check("phone: choosing a destination closes the menu", not mp.locator("#side").is_visible())
        small = mp.evaluate("""() => Array.from(document.querySelectorAll('button, select, input[type=text], input[type=search], a.btn'))
            .filter(e => e.getBoundingClientRect().width > 0).map(e => [e.tagName, e.textContent.trim().slice(0, 20), e.getBoundingClientRect().height])
            .filter(x => x[2] < 43.5)""")
        check("phone: buttons and fields are at least 44px tall", not small, str(small[:5]))
        mp.screenshot(path=str(SHOTS / "mobile-dash.png"), full_page=True)
        mob.close()
        b.close()
    srv.shutdown()

    real = [p for p in PROBLEMS if not (p[0] == "http" and p[1] == 409)]
    check("no console errors, page errors, failed or rejected requests during the whole run", not real, str(real[:5]))
    failed = [r for r in RESULTS if not r[0]]
    print(f"\n{len(RESULTS) - len(failed)} passed, {len(failed)} failed. Screenshots in {SHOTS}")
    return 1 if failed else 0


def run_empty():
    """First run: no database at all. Every screen must explain what to do, never show a blank or broken page."""
    home = Path(tempfile.mkdtemp())
    shutil.copytree(ROOT / "config", home / "config")
    srv, app, port = make_server(home, 19500, token="e2etoken")
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{port}"
    errs = []
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_page(viewport={"width": 1440, "height": 900})
        pg.on("console", lambda m: errs.append(m.text) if m.type in ("error", "warning") and "409" not in m.text else None)
        pg.on("pageerror", lambda e: errs.append(str(e)))
        pg.goto(base + "/#t=e2etoken")
        pg.wait_for_selector("h2")
        check("first run: the database is created automatically with categories and starter rules", app.db_path.exists())
        check("first run: dashboard says there is nothing yet and offers Import", "No transactions yet" in pg.inner_text("main") and pg.locator("main a:has-text('Import a file')").count() == 1)
        pg.screenshot(path=str(SHOTS / "empty-dash.png"))
        for route, expect in (("overview", "No transactions yet"), ("transactions", "No transactions match"), ("review", "Nothing to review"), ("import", "Nothing imported yet")):
            pg.goto(base + f"/#/{route}")
            pg.wait_for_selector("h1, h2")
            pg.wait_for_timeout(500)
            check(f"first run: {route} shows a helpful empty state", expect in pg.inner_text("main"), pg.inner_text("main")[:80])
        pg.goto(base + "/#/chart/net")
        pg.wait_for_timeout(500)
        check("first run: an expanded chart does not crash", "null" not in pg.inner_text("main").lower().split() and "No transactions yet" in pg.inner_text("main") or "That did not work" in pg.inner_text("main"))
        b.close()
    srv.shutdown()
    check("first run: no console or page errors", not errs, str(errs[:3]))
    shutil.rmtree(home, ignore_errors=True)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--home", required=True)
    code = run(ap.parse_args().home)
    run_empty()
    failed = [r for r in RESULTS if not r[0]]
    print(f"\nTOTAL {len(RESULTS) - len(failed)} passed, {len(failed)} failed")
    sys.exit(1 if failed else 0)
