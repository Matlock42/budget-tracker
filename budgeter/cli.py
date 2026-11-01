"""Command line interface:  python -m budgeter [--home DIR] <command>"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import bankmap
from . import bootstrap as boot
from . import categories as cats
from . import engine
from . import importer as imp
from . import maintenance
from . import reports as rp
from . import review as rv
from . import rules as rl
from .db import connect
from .normalize import Normalizer
from .profiles import detect, load_profiles
from .sniff import guess_profile
from .transforms import ProfileError


def money(cents: int) -> str:
    return f"{'-' if cents < 0 else ''}${abs(cents) / 100:,.2f}"


def table(headers, rows):
    rows = [[str(c) for c in r] for r in rows]
    widths = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)]
    print("  ".join(h.ljust(w) for h, w in zip(headers, widths)))
    print("  ".join("-" * w for w in widths))
    for r in rows:
        print("  ".join(c.ljust(w) for c, w in zip(r, widths)))


class Ctx:
    def __init__(self, home: str):
        self.home = Path(home)
        self.config = self.home / "config"
        self.db_path = self.home / "data" / "budget.db"

    def db(self):
        if not self.db_path.exists():
            raise SystemExit(f"No database at {self.db_path}. Run:  python -m budgeter init")
        return connect(self.db_path)


def ask(prompt: str) -> str:
    if not sys.stdin.isatty():
        raise SystemExit(f"Input needed ({prompt.strip()}) but this isn't an interactive terminal. "
                         "Re-run interactively, or pass --account.")
    return input(prompt).strip()


# ------------------------------------------------------------------ commands

def cmd_init(a, ctx: Ctx):
    conn = connect(ctx.db_path)
    n = cats.seed_if_empty(conn, ctx.config / "categories.toml")
    bm = ""
    if n and (ctx.config / "bank_category_map.toml").exists():
        r = bankmap.load_toml(conn, ctx.config / "bank_category_map.toml")
        bm = f", {r['loaded']} bank-category suggestions"
    print(f"Database ready at {ctx.db_path}" + (f" ({n} categories loaded{bm})" if n else " (already initialised)"))


def cmd_serve(a, ctx: Ctx):
    from .web.server import serve
    serve(ctx.home, a.port, not a.no_browser)


def cmd_renormalize(a, ctx: Ctx):
    conn = ctx.db()
    r = maintenance.renormalize(conn, ctx.config, dry_run=a.dry_run)
    print(f"{'DRY RUN - ' if a.dry_run else ''}{r['changed']} of {r['rows']} rows get a different merchant key"
          + (" (nothing written)." if a.dry_run else "."))
    if r["pairs"]:
        table(["old key", "new key", "rows"], [(o[:38], n[:38], c) for o, n, c in r["pairs"][:30]])
        if len(r["pairs"]) > 30:
            print(f"... and {len(r['pairs']) - 30} more key changes")
    if r["migrated"]:
        print(f"\n{len(r['migrated'])} rule(s) {'would move' if a.dry_run else 'moved'} to the repaired key:")
        table(["rule", "was", "now"], [(i, o[:36], n[:36]) for i, o, n in r["migrated"]])
    lost = [x for x in r["affected_rules"]]
    if lost:
        print(f"\n{len(lost)} rule(s) match fewer rows under the new keys and need a look (`rules list`, then `rules rm ID` and re-save in `review`):")
        table(["rule", "pattern", "matched", "now"], [(x["rule_id"], x["pattern"][:36], x["before"], x["after"]) for x in lost])
    if r["engine"]:
        e = r["engine"]
        print(f"\nPending rows re-checked: {e['categorised']} categorised by rules, {e['suggested']} with a suggestion, {e['unresolved']} still need a category.")
    if a.dry_run and r["changed"]:
        print("\nRun again without --dry-run to apply. Categories you set are never changed.")


def cmd_bank_map(a, ctx: Ctx):
    conn = ctx.db()
    if a.action == "load":
        r = bankmap.load_toml(conn, ctx.config / "bank_category_map.toml")
        print(f"Loaded {r['loaded']} bank-category suggestions." + (f" No suggestion for: {', '.join(r['skipped'])}." if r["skipped"] else ""))
    else:
        table(["bank category", "suggests"], [tuple(r) for r in bankmap.rows(conn)])


def cmd_profiles(a, ctx: Ctx):
    profiles, errors = load_profiles(ctx.config / "profiles")
    table(["profile", "ver", "account from", "detects on"],
          [(p.name, p.version, p.account.source, ", ".join(p.detect_headers[:4]) + "...") for p in profiles])
    for e in errors:
        print(f"\n!! {e}")


def _load_for_file(a, ctx):
    profiles, errors = load_profiles(ctx.config / "profiles")
    for e in errors:
        print(f"warning: skipped invalid profile - {e}")
    return profiles


def cmd_profile_draft(a, ctx: Ctx):
    headers, rows, _ = imp.read_table(a.file, a.skip_rows)
    toml, notes = guess_profile(headers, rows, a.name, Path(a.file).name)
    out = Path(a.out) if a.out else ctx.config / "profiles" / f"{a.name}.toml"
    if out.exists() and not a.force:
        raise SystemExit(f"{out} exists (use --force to overwrite)")
    out.write_text(toml, encoding="utf-8")
    print(f"Draft profile written to {out}\n")
    for n in notes:
        print(f"  - {n}")
    print(f"\nReview it, then test with:  python -m budgeter import {a.file} --dry-run")


def cmd_import(a, ctx: Ctx):
    conn = ctx.db()
    profiles = _load_for_file(a, ctx)
    skip = a.skip_rows
    if a.profile:
        profile = next((p for p in profiles if p.name == a.profile), None)
        if not profile:
            raise SystemExit(f"No profile named {a.profile!r}. Available: {', '.join(p.name for p in profiles)}")
        skip = skip or profile.skip_rows
    else:
        headers, _, _ = imp.read_table(a.file, skip)
        det = detect(headers, profiles)
        profile = det.profile
        if not profile:
            print(f"No saved profile matches the columns in {a.file}:\n  {', '.join(headers)}\n")
            for p, sc in det.near_misses:
                print(f"  close: {p.name} ({sc:.0%} of its columns present) - the format may have changed")
            print(f"\nDraft a new one with:\n  python -m budgeter profile-draft {a.file} --name <new-profile-name>")
            raise SystemExit(2)
        if det.also_matched:
            print(f"note: also matched {', '.join(p.name for p in det.also_matched)}; using the most specific.")
        skip = skip or profile.skip_rows
    headers, rows, sha = imp.read_table(a.file, skip, profile.delimiter)
    missing = profile.missing_columns(headers)
    if missing:
        raise SystemExit(f"Profile {profile.name!r} expects columns not in this file: {missing}")

    norm = Normalizer.from_file(ctx.config / "normalize.toml")
    res = imp.parse_rows(profile, headers, rows, norm)
    report = imp.validate(res, a.max_error_rate)
    prev = imp.previous_import(conn, sha)

    print(f"File:    {Path(a.file).name}   Profile: {profile.name} v{profile.version}")
    if prev:
        print(f"note:    this exact file was already imported on {prev['imported_at']} ({prev['rows_added']} rows added)")
    print(f"Rows:    {len(res.rows)} parsed, {len(res.errors)} failed")
    for m in report.info:
        print(f"info:    {m}")
    for m in report.warnings:
        print(f"WARNING: {m}")
    if res.errors:
        for ln, m in res.errors[:10]:
            print(f"  line {ln}: {m}")
    if report.errors:
        for m in report.errors:
            print(f"ERROR:   {m}")
        print("\nNothing was imported. Fix the profile (or the file) and try again.")
        raise SystemExit(1)

    plans = imp.plan_accounts(conn, profile, res.rows, a.account)
    if not a.dry_run:
        for p in plans.values():
            while p.needs_name:
                existing = ", ".join(r["name"] for r in conn.execute("SELECT name FROM accounts ORDER BY name"))
                what = f"card ending {p.ref.label}" if p.ref.kind == "key" else "this file"
                hint = f" (existing: {existing})" if existing and p.ref.kind == "prompt" else ""
                name = ask(f"What account is {what}?{hint} ")
                if name:
                    imp.assign_name(conn, p, name)

    dates = sorted(r.txn_date for r in res.rows)
    out = sum(r.amount_cents for r in res.rows if r.amount_cents < 0)
    inn = sum(r.amount_cents for r in res.rows if r.amount_cents > 0)
    print(f"Dates:   {dates[0]} .. {dates[-1]}")
    print(f"Money:   {money(out)} out, {money(inn)} in")
    print("Accounts: " + ", ".join(f"{p.display()} ({sum(r.acct == k for r in res.rows)} rows)" for k, p in plans.items()))
    new, dup_db, dup_file = imp.preview_dedupe(conn, res.rows, plans)
    print(f"Dedupe:  {new} new, {dup_db} already in database, {dup_file} repeated within the file")
    print("\nPreview (first 8 rows as understood):")
    table(["date", "account", "amount", "description", "merchant key"],
          [(r.txn_date, plans[r.acct].display()[:14], money(r.amount_cents), r.description[:34], r.merchant_key[:30])
           for r in res.rows[:8]])

    if a.dry_run:
        print("\nDry run - nothing written.")
        return
    if not a.yes and ask(f"\nImport {new} new rows? [y/N] ").lower() not in ("y", "yes"):
        raise SystemExit("Cancelled; nothing written.")
    r = imp.commit(conn, profile, res, plans, Path(a.file).name, sha)
    print(f"\nImported: {r['added']} added, {r['duplicates']} duplicates skipped (import #{r['import_id']}).")
    if r["added"] and not a.no_apply:
        print_apply(conn, engine.run(conn))


def cmd_stats(a, ctx: Ctx):
    conn = ctx.db()
    rows = conn.execute("""SELECT a.name, COUNT(*) n, MIN(txn_date) lo, MAX(txn_date) hi,
                                  SUM(CASE WHEN amount_cents<0 THEN amount_cents ELSE 0 END) outflow,
                                  SUM(CASE WHEN amount_cents>0 THEN amount_cents ELSE 0 END) inflow,
                                  SUM(needs_review) review
                           FROM transactions t JOIN accounts a ON a.id = t.account_id
                           GROUP BY a.id ORDER BY a.name""").fetchall()
    table(["account", "rows", "from", "to", "out", "in", "to review"],
          [(r["name"], r["n"], r["lo"], r["hi"], money(r["outflow"]), money(r["inflow"]), r["review"]) for r in rows])
    print("\nImports:")
    table(["#", "when", "file", "profile", "added", "dupes"],
          [(r["id"], r["imported_at"], r["file_name"], f"{r['profile']} v{r['profile_version']}",
            r["rows_added"], r["rows_duplicate"])
           for r in conn.execute("SELECT * FROM import_log ORDER BY id DESC LIMIT 10")])


def cmd_categories(a, ctx: Ctx):
    conn = ctx.db()
    try:
        if a.action == "list":
            table(["name", "type", "archived", "transactions"],
                  [(c["name"], c["type"], "yes" if c["archived"] else "", conn.execute(
                      "SELECT COUNT(*) FROM transactions WHERE category_id = ?", (c["id"],)).fetchone()[0])
                   for c in cats.list_categories(conn, include_archived=True)])
        elif a.action == "add":
            cats.add(conn, a.args[0], a.type)
            print(f"Added {a.args[0]!r} ({a.type}).")
        elif a.action == "rename":
            cats.rename(conn, a.args[0], a.args[1])
            print(f"Renamed {a.args[0]!r} -> {a.args[1]!r}; everything that used it follows automatically.")
        elif a.action == "type":
            cats.set_type(conn, a.args[0], a.type)
        elif a.action in ("archive", "unarchive"):
            cats.set_archived(conn, a.args[0], a.action == "archive")
        elif a.action == "merge":
            r = cats.merge(conn, a.args[0], a.args[1])
            print(f"Moved {r['transactions']} transactions and {r['rules']} rules into {a.args[1]!r}; archived {a.args[0]!r}.")
            if r["type_differs"]:
                print("note: the two categories had different types.")
    except (cats.CategoryError, IndexError) as e:
        raise SystemExit(f"error: {e if isinstance(e, cats.CategoryError) else 'missing argument(s)'}")



# ------------------------------------------------------- categorising (milestone 2)

def print_apply(conn, s: engine.Summary, dry_run=False):
    verb = "would be" if dry_run else "were"
    print(f"\nCategorising {s.targets} unreviewed rows ({'dry run' if dry_run else 'applied'}):")
    print(f"  {sum(s.by_rule.values()):>5} {verb} categorised by rules")
    print(f"  {s.fuzzy_auto:>5} {verb} categorised by near-identical match (spot-check: txns --method fuzzy)")
    print(f"  {s.suggested:>5} have a suggestion waiting in review")
    if s.held:
        print(f"  {s.held:>5} are held for manual review (hold rules, e.g. checks)")
    print(f"  {s.unresolved:>5} still need a category")
    if s.by_rule:
        pats = {r.id: r.pattern for r in rl.load_rules(conn, enabled_only=False)}
        top = ", ".join(f"{pats.get(i, '#' + str(i))} x{n}" for i, n in s.by_rule.most_common(5))
        print(f"  busiest rules: {top}")
    if s.unresolved:
        print("  -> run:  python -m budgeter review")


def cmd_apply(a, ctx: Ctx):
    conn = ctx.db()
    print_apply(conn, engine.run(conn, reapply=a.reapply, use_fuzzy=not a.no_fuzzy, dry_run=a.dry_run), a.dry_run)


def _cat_name_map(conn):
    return {c["id"]: c["name"] for c in cats.list_categories(conn, include_archived=True)}


def cmd_rules(a, ctx: Ctx):
    conn = ctx.db()
    names = _cat_name_map(conn)
    try:
        if a.action == "list":
            rows = rl.load_rules(conn, enabled_only=False)
            if a.category:
                cid = cats.get(conn, a.category)["id"]
                rows = [r for r in rows if r.category_id == cid]
            hits = {r["rule_id"]: r["n"] for r in conn.execute(
                "SELECT rule_id, COUNT(*) n FROM transactions WHERE rule_id IS NOT NULL GROUP BY rule_id")}
            table(["id", "pattern", "type", "category", "conditions", "pri", "flags", "hits"],
                  [(r.id, r.pattern[:34], r.match_type + ("" if r.match_field == "merchant_key" else "/desc"),
                    names[r.category_id] if r.category_id else "(hold: manual review)", _conditions(conn, r), r.priority,
                    ("review " if r.always_review else "") + ("" if r.enabled else "OFF"), hits.get(r.id, 0))
                   for r in rows])
        elif a.action in ("add", "test"):
            if not a.args:
                raise rl.RuleError("give a pattern")
            kw = dict(match_type="regex" if a.regex else "contains", match_field=a.field, min=a.min, max=a.max,
                      mcc=a.mcc, account=a.account, priority=a.priority, always_review=a.always_review, note=a.note)
            category = None if a.hold else (a.category or next(iter(names.values())))
            if a.action == "add" and not a.category and not a.hold:
                raise rl.RuleError("--category is required (or --hold to always send matches to manual review)")
            rule = rl.make_rule(conn, a.args[0], category, **kw)
            if a.action == "add":
                rl.find_identical(conn, rule)          # raises with a clear message if it conflicts
            pv = rl.preview_rule(conn, rule)
            print(f"Pattern {a.args[0]!r} matches {len(pv.matches)} transactions "
                  f"({pv.pending} unreviewed; settled: {dict(pv.settled_by_category) or 'none'}).")
            for t in pv.matches[:5]:
                print(f"   {t['txn_date']}  {money(t['amount_cents']):>10}  {t['merchant_key'][:40]}")
            if a.action == "add":
                if pv.contradicts and not a.force:
                    raise rl.RuleError(f"{len(pv.contradicts)} already-categorised rows would disagree with this rule "
                                       f"(e.g. {pv.contradicts[0]['merchant_key']!r}). Use --force to add anyway.")
                rid, new = rl.add_rule(conn, rule)
                print(f"{'Added' if new else 'Already exists as'} rule #{rid}." + ("  Run `apply` to use it." if new else ""))
        elif a.action in ("rm", "enable", "disable"):
            rid = int(a.args[0])
            if a.action == "rm":
                rl.delete_rule(conn, rid)
            else:
                rl.set_enabled(conn, rid, a.action == "enable")
            print(f"Rule #{rid}: {a.action} done. Rows it already categorised keep their category; "
                  "`apply --reapply` re-evaluates them.")
        elif a.action == "check":
            bad = rl.find_contradictions(conn)
            if not bad:
                print("No rule is contradicted by your manual categorisations.")
            for rule, rows in bad:
                print(f"\nRule #{rule.id}  {rule.pattern!r} -> {names[rule.category_id]}  is contradicted by {len(rows)} manual row(s):")
                for t in rows[:5]:
                    print(f"   #{t['id']} {t['txn_date']} {money(t['amount_cents']):>10} {t['merchant_key'][:34]}  -> {names[t['category_id']]}")
            if bad:
                print("\nFix by narrowing the rule (amount range / longer pattern) or deleting it.")
        elif a.action == "export":
            print(f"Wrote {rl.export_csv(conn, a.args[0])} rules to {a.args[0]}")
        elif a.action == "import":
            r = rl.import_csv(conn, a.args[0])
            print(f"Imported rules: {r['created']} created, {r['skipped_duplicates']} duplicates skipped. Run `apply`.")
    except (rl.RuleError, cats.CategoryError, IndexError, ValueError) as e:
        raise SystemExit(f"error: {e}")


def _conditions(conn, r) -> str:
    out = []
    if r.min_cents is not None or r.max_cents is not None:
        out.append(f"${(r.min_cents or 0) / 100:g}-{'' if r.max_cents is None else '$%g' % (r.max_cents / 100)}")
    if r.mcc:
        out.append(f"mcc {r.mcc}")
    if r.account_id is not None:
        out.append(conn.execute("SELECT name FROM accounts WHERE id = ?", (r.account_id,)).fetchone()[0])
    return ", ".join(out)


def cmd_txns(a, ctx: Ctx):
    conn = ctx.db()
    names = _cat_name_map(conn)
    where, params = [], []
    if a.unreviewed:
        where.append("t.category_id IS NULL")
    if a.category:
        where.append("t.category_id = ?")
        params.append(cats.get(conn, a.category)["id"])
    if a.method:
        where.append("t.cat_method = ?")
        params.append(a.method)
    if a.search:
        where.append("(t.description LIKE ? OR t.merchant_key LIKE ?)")
        params += [f"%{a.search}%"] * 2
    if a.account:
        where.append("ac.name = ?")
        params.append(a.account)
    q = ("SELECT t.*, ac.name AS acct FROM transactions t JOIN accounts ac ON ac.id = t.account_id"
         + (" WHERE " + " AND ".join(where) if where else "") + " ORDER BY t.txn_date DESC, t.id DESC LIMIT ?")
    rows = conn.execute(q, (*params, a.limit)).fetchall()
    table(["id", "date", "account", "amount", "merchant key", "category", "how"],
          [(t["id"], t["txn_date"], t["acct"][:10], money(t["amount_cents"]), t["merchant_key"][:30],
            names.get(t["category_id"]) or ("? " + names[t["suggested_category_id"]] if t["suggested_category_id"]
                                            else "HELD (manual)" if (t["suggestion_note"] or "").startswith(engine.HELD_PREFIX)
                                            else "UNREVIEWED"),
            t["cat_method"] or "") for t in rows])


def cmd_set_category(a, ctx: Ctx):
    conn = ctx.db()
    try:
        if a.clear:
            print(f"{rv.send_back(conn, a.ids)} row(s) sent back to the review queue.")
            return
        if not a.category:
            raise rl.RuleError("give --category (or --clear)")
        r = rv.set_category(conn, a.ids, a.category, save_rule=a.save_rule, pattern=a.pattern)
        print(f"Set {r['updated']} row(s) to {a.category!r} (manual; rules won't change it).")
        names = {x.id: x for x in rl.load_rules(conn, enabled_only=False)}
        for rid, n in r["contradicted_rules"].items():
            rule = names.get(rid)
            if rule:
                print(f"note: {n} of these followed rule #{rid} ({rule.pattern!r} -> {_cat_name_map(conn)[rule.category_id]}). "
                      "If that rule is wrong, narrow or delete it:  rules check")
        if r["rule_id"]:
            print(f"Saved as rule #{r['rule_id']}.")
    except (rl.RuleError, cats.CategoryError) as e:
        raise SystemExit(f"error: {e}")


def cmd_bootstrap(a, ctx: Ctx):
    conn = ctx.db()
    try:
        lm = boot.load_label_map(ctx.config / "label_map.toml")
        rep = boot.bootstrap(conn, lm, a.profile, a.label_key, a.dry_run)
    except rl.RuleError as e:
        raise SystemExit(f"error: {e}")
    print(f"{'DRY RUN - ' if a.dry_run else ''}Bootstrap from {rep.rows_with_label} labelled rows:")
    print(f"  {rep.rows_assigned} rows {'would get' if a.dry_run else 'got'} your historic label as their category")
    if rep.refined:
        print(f"  {rep.refined} of them were refined by a more specific income rule (e.g. interest vs salary)")
    print(f"  {len(rep.rules_new)} new rules {'proposed' if a.dry_run else 'created'}"
          f"  ({rep.rules_existing} already existed)")
    for p, c, n in rep.rules_new[:25]:
        print(f"     {p!r:44} -> {c}" + (f"   (covers {n} merchant variants)" if n > 1 else ""))
    if len(rep.rules_new) > 25:
        print(f"     ... and {len(rep.rules_new) - 25} more (rules list --category X)")
    if rep.unmapped:
        print("\nLabels with no mapping yet (rows left for review). Decide in config/label_map.toml, then re-run:")
        for label, (n, ex) in rep.unmapped.items():
            print(f"  {label!r}: {n} rows, e.g. {', '.join(ex)}")
    if rep.ambiguous:
        print("\nMerchants you labelled inconsistently (no rule written; each row kept its own label):")
        for key, per in rep.ambiguous[:10]:
            parts = "; ".join(f"{c}: {n} rows ${lo:,.2f}-${hi:,.2f}" for c, (n, lo, hi) in per.items())
            print(f"  {key}: {parts}")
        print("  Tip: if the amounts separate cleanly, add rules with --min/--max.")
    if rep.engine_summary and rep.engine_summary.targets:
        print_apply(conn, rep.engine_summary)


def cmd_review(a, ctx: Ctx):
    conn = ctx.db()
    cat_rows = cats.list_categories(conn)
    groups = rv.pending_groups(conn)
    if not groups:
        print("Nothing to review.")
        return
    print(f"{len(groups)} merchants to review ({sum(g.n for g in groups)} transactions).")
    print("Type a category (name, prefix, or number), ENTER to accept the suggestion, "
          "s = skip, l = list categories, q = quit.\n")
    _print_cats(cat_rows)
    done = 0
    for i, g in enumerate(groups, 1):
        print(f"\n[{i}/{len(groups)}] {g.key}   x{g.n}   {money(g.total_cents)}   {g.first}..{g.last}")
        print(f"      sample: {g.sample[:70]}")
        if g.bank_categories:
            print(f"      bank hint: {', '.join(g.bank_categories)}")
        if g.held:
            print(f"      HELD: every row gets its own decision ({g.note})")
            for tid in g.ids:
                t = conn.execute("SELECT * FROM transactions WHERE id = ?", (tid,)).fetchone()
                while True:
                    print(f"      #{t['id']}  {t['txn_date']}  {money(t['amount_cents']):>10}  {t['description'][:48]}")
                    ans = ask("      category (s = skip, q = quit)> ")
                    if ans.lower() == "q":
                        print(f"Stopped. {done} merchants resolved.")
                        return
                    if ans.lower() == "s":
                        break
                    hits = [cat_rows[int(ans) - 1]] if ans.isdigit() and 1 <= int(ans) <= len(cat_rows) else cats.search(conn, ans)
                    if len(hits) == 1:
                        rv.set_category(conn, [tid], hits[0]["name"])
                        print(f"      -> {hits[0]['name']}")
                        break
                    print("      " + ("ambiguous: " + ", ".join(h["name"] for h in hits) if hits else "no such category"))
            done += 1
            continue
        if g.suggested_name:
            print(f"      suggestion: {g.suggested_name}  ({g.note})")
        cat = None
        while cat is None:
            ans = ask("category> ")
            if ans.lower() == "q":
                print(f"Stopped. {done} merchants resolved.")
                return
            if ans.lower() == "s":
                break
            if ans.lower() == "l":
                _print_cats(cat_rows)
                continue
            if ans == "" and g.suggested_name:
                cat = g.suggested_name
            elif ans.isdigit() and 1 <= int(ans) <= len(cat_rows):
                cat = cat_rows[int(ans) - 1]["name"]
            elif ans:
                hits = cats.search(conn, ans)
                if len(hits) == 1:
                    cat = hits[0]["name"]
                elif hits:
                    print("   ambiguous: " + ", ".join(h["name"] for h in hits))
                else:
                    print("   no such category (l to list)")
        if cat is None:
            continue
        cid = cats.get(conn, cat)["id"]
        pattern = rv.propose(conn, g.key, cid)
        pend_other = sum(len(o.ids) for o in groups if o.key != g.key and
                         (o.key == pattern or o.key.startswith(pattern + " ")))
        extra = f"; also covers {pend_other} other pending rows" if pend_other else ""
        ans = ask(f"   -> {cat}. Save rule for {pattern!r}{extra}? [Y]es / [n]o, one-off / or type a different pattern: ")
        try:
            if ans.lower() in ("", "y", "yes"):
                r = rv.resolve_group(conn, g.key, cat, save_rule=True, pattern=pattern)
            elif ans.lower() in ("n", "no"):
                r = rv.resolve_group(conn, g.key, cat, save_rule=False)
            else:
                r = rv.resolve_group(conn, g.key, cat, save_rule=True, pattern=ans)
        except rl.RuleError as e:
            print(f"   error: {e} - skipped")
            continue
        done += 1
        print(f"   done: {r.rows_set} rows" + (f", rule #{r.rule_id} {'saved' if r.rule_created else '(existing)'}" if r.rule_id else "")
              + (f", +{r.also_categorised} other rows caught" if r.also_categorised else ""))
    print(f"\nReview complete. {done} merchants resolved.")


def _print_cats(cat_rows):
    for i in range(0, len(cat_rows), 3):
        print("  " + "".join(f"{j + 1:>2}. {cat_rows[j]['name']:<24}" for j in range(i, min(i + 3, len(cat_rows)))))


# --------------------------------------------------------- reports (milestone 3a)

def _range(a):
    return (getattr(a, "start", None), getattr(a, "end", None))


def cmd_report(a, ctx: Ctx):
    conn = ctx.db()
    start, end = _range(a)
    try:
        if a.what == "summary":
            s = rp.summary(conn, start, end, a.account)
            if not s["count"]:
                print("No transactions in that range.")
                return
            print(f"{s['first']} .. {s['last']}   {s['count']} transactions (transfers excluded from totals: {s['transfer_count']})")
            inc = [(f"  {n}", money(c)) for n, c in sorted(s["income_by_category"].items(), key=lambda kv: -kv[1])]
            table(["", "amount"], [
                ("Income", money(s["income"])), *(inc if len(inc) > 1 else []), ("Spending", money(-s["spending"])),
                ("Unreviewed, money out", money(-s["unreviewed_out"])), ("Unreviewed, money in", money(s["unreviewed_in"])),
                ("Net cash flow", money(s["net"]))])
            if s["unreviewed_count"]:
                print(f"\n{s['unreviewed_count']} unreviewed rows are NOT inside any category above. Run `review`.")
            u = rp.uncounted_transfers(conn, start, end)
            if u["count"]:
                print(f"\nNote: {u['count']} outgoing transfers ({money(u['cents'])}) have no matching account loaded, e.g. payments to a card "
                      "you haven't imported. Whatever they paid for is missing from Spending, so net cash flow looks better than it is. "
                      "See `report transfers`.")
        elif a.what == "categories":
            lines = rp.by_period(conn, start, end, a.by, a.account)
            periods = sorted({l.period for l in lines})
            cells: dict = {}
            for l in lines:
                cells[(l.type, l.category, l.period)] = l.cents
            keys = sorted({(l.type, l.category) for l in lines}, key=lambda k: (["income", "spending", "unreviewed"].index(k[0]), k[1]))
            table(["category", "type", *periods, "total"],
                  [(c, t, *(money(cells.get((t, c, p), 0)) for p in periods), money(sum(cells.get((t, c, p), 0) for p in periods)))
                   for t, c in keys])
            print("\nSpending and unreviewed: positive = money out. Income: positive = money in.")
        elif a.what == "medical":
            m = rp.medical_fsa(conn, start, end, a.account)
            table(["", "amount"], [("Medical/Wellbeing, gross", money(m["gross"])), ("FSA reimbursed", money(m["reimbursed"])),
                                   ("Out of pocket after FSA", money(m["net"]))])
            print("\nReimbursements arrive weeks after the expense, so net is most meaningful over a full plan year.")
        elif a.what == "fsa":
            st = rp.fsa_status(conn, a.plan, _today(a))
            if not st:
                print("No FSA plan yet. Add one:  python -m budgeter fsa add \"2026\" --start 2026-01-01 --end 2026-12-31 --election 2500")
                return
            print(f"FSA plan {st['name']}  {st['start']} .. {st['end']}" + ("  (ended)" if st["ended"] else ""))
            table(["", ""], [("Election", money(st["election"])), ("Used (reimbursements received)", money(st["used"])),
                             ("Remaining", money(st["remaining"])), ("Used / elapsed", f"{st['pct_used']}% / {st['pct_elapsed']}% of the year"),
                             ("Days left", st["days_left"])])
            if st["at_risk"]:
                print(f"\nUse-or-lose: {money(st['remaining'])} unclaimed with {st['days_left']} days left.")
            print("\n'Used' counts reimbursements received, not claims filed. FSA debit-card purchases never touch the bank, so they are not counted.")
        elif a.what == "flow":
            rows = rp.flow(conn, a.by, start, end, a.account)
            ma = rp.moving_average([r["net"] for r in rows], a.ma)
            table(["period", "income", "expenses", "net", f"{a.ma}-period avg", "savings rate"],
                  [(r["period"], money(r["income"]), money(-r["expenses"]), money(r["net"]), "" if m is None else money(round(m)),
                    "no income" if r["savings_rate"] is None else f"{r['savings_rate']:.0f}%")
                   for r, m in zip(rows, ma)])
        elif a.what == "days":
            hm = rp.daily_spending(conn, start, end, a.account)
            if not hm["days"]:
                print("No spending in that range.")
                return
            top = sorted(hm["days"], key=lambda d: -d["cents"])[:a.top]
            table(["date", "spent", "rows"], [(d["date"], money(d["cents"]), d["count"]) for d in top])
            names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
            print("\nAverage per weekday:  " + "   ".join(f"{n} {money(v)}" for n, v in zip(names, hm["weekday_avg"])))
        elif a.what == "anomalies":
            res = rp.detect(conn, _today(a))
            for n in res["notes"]:
                print(f"note: {n}")
            if not res["anomalies"]:
                print("Nothing unusual found.")
            for an in res["anomalies"]:
                print(f"[{an.severity:4}] {an.kind:14} {an.reason}   (ids: {', '.join(map(str, an.txn_ids[:6]))})")
        elif a.what == "transfers":
            res = rp.pair_transfers(conn, start, end)
            print(f"{len(res['pairs'])} matched pairs, {len(res['unmatched'])} unmatched legs"
                  f" (+{len(res['outside_range'])} outside the other accounts' date range, not an error).")
            if res["unmatched"]:
                print("\nUnmatched (a missing import, or an account you haven't loaded):")
                table(["id", "date", "account", "amount", "merchant key"],
                      [(t["id"], t["txn_date"], t["acct"], money(t["amount_cents"]), t["merchant_key"][:34]) for t in res["unmatched"]])
    except rp.ReportError as e:
        raise SystemExit(f"error: {e}")


def _today(a):
    from datetime import date
    return date.fromisoformat(a.as_of) if getattr(a, "as_of", None) else date.today()


def cmd_fsa(a, ctx: Ctx):
    conn = ctx.db()
    try:
        if a.action == "add":
            rp.add_fsa_plan(conn, a.name, a.start, a.end, a.election)
            print(f"Added FSA plan {a.name!r}: {a.start} .. {a.end}, election {a.election}.")
        else:
            table(["name", "start", "end", "election"], [(p["name"], p["start_date"], p["end_date"], money(p["election_cents"]))
                                                       for p in rp.fsa_plans(conn)])
    except rp.ReportError as e:
        raise SystemExit(f"error: {e}")


# --------------------------------------------------------------------- main

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="budgeter", description="Local budget importer and categoriser.")
    ap.add_argument("--home", default=".", help="project folder containing config/ and data/ (default: .)")
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("init", help="create the database and load categories").set_defaults(fn=cmd_init)
    sub.add_parser("profiles", help="list import profiles").set_defaults(fn=cmd_profiles)
    sub.add_parser("stats", help="per-account totals and import history").set_defaults(fn=cmd_stats)

    p = sub.add_parser("import", help="import a bank CSV")
    p.add_argument("file")
    p.add_argument("--profile", help="force a profile instead of auto-detecting")
    p.add_argument("--account", help="account name for a file that needs one")
    p.add_argument("--skip-rows", type=int, default=0, help="junk lines before the header row")
    p.add_argument("--dry-run", action="store_true", help="show what would happen; write nothing")
    p.add_argument("--yes", action="store_true", help="don't ask for confirmation")
    p.add_argument("--max-error-rate", type=float, default=0.0, help="tolerated share of unparseable rows (default 0)")
    p.add_argument("--no-apply", action="store_true", help="don't run rules on the new rows")
    p.set_defaults(fn=cmd_import)

    p = sub.add_parser("profile-draft", help="guess a profile for an unrecognised file")
    p.add_argument("file")
    p.add_argument("--name", required=True)
    p.add_argument("--out")
    p.add_argument("--skip-rows", type=int, default=0)
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_profile_draft)


    p = sub.add_parser("apply", help="run rules + fuzzy matching on unreviewed rows")
    p.add_argument("--reapply", action="store_true", help="also re-evaluate rows earlier categorised by rules/fuzzy (never manual ones)")
    p.add_argument("--no-fuzzy", action="store_true")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_apply)

    p = sub.add_parser("rules", help="list / add / test / rm / enable / disable / check / export / import")
    p.add_argument("action", choices=["list", "add", "test", "rm", "enable", "disable", "check", "export", "import"])
    p.add_argument("args", nargs="*")
    p.add_argument("--category")
    p.add_argument("--regex", action="store_true")
    p.add_argument("--field", choices=["merchant_key", "description"], default="merchant_key")
    p.add_argument("--min", help="minimum amount in dollars (absolute value)")
    p.add_argument("--max", help="maximum amount in dollars (absolute value)")
    p.add_argument("--mcc")
    p.add_argument("--account")
    p.add_argument("--priority", type=int, default=100, help="lower runs first (default 100)")
    p.add_argument("--always-review", action="store_true", help="match only suggests; you still confirm")
    p.add_argument("--hold", action="store_true", help="matches get no category and no suggestion: always manual, row by row")
    p.add_argument("--note")
    p.add_argument("--force", action="store_true", help="add even if it disagrees with rows you already categorised")
    p.set_defaults(fn=cmd_rules)

    sub.add_parser("review", help="interactively categorise unresolved merchants").set_defaults(fn=cmd_review)

    p = sub.add_parser("txns", help="list transactions")
    p.add_argument("--unreviewed", action="store_true")
    p.add_argument("--category")
    p.add_argument("--method", choices=["rule", "fuzzy", "manual"])
    p.add_argument("--search")
    p.add_argument("--account")
    p.add_argument("--limit", type=int, default=25)
    p.set_defaults(fn=cmd_txns)

    p = sub.add_parser("set-category", help="override the category of specific transactions (ids from `txns`)")
    p.add_argument("ids", nargs="+", type=int)
    p.add_argument("--category")
    p.add_argument("--clear", action="store_true", help="send back to the review queue")
    p.add_argument("--save-rule", action="store_true")
    p.add_argument("--pattern")
    p.set_defaults(fn=cmd_set_category)

    p = sub.add_parser("bootstrap", help="build rules from your old hand-labelled history")
    p.add_argument("--profile", default="legacy-seed")
    p.add_argument("--label-key", default="Category")
    p.add_argument("--dry-run", action="store_true")
    p.set_defaults(fn=cmd_bootstrap)

    p = sub.add_parser("report", help="summary | categories | medical | fsa | anomalies | transfers")
    p.add_argument("what", choices=["summary", "categories", "flow", "days", "medical", "fsa", "anomalies", "transfers"])
    p.add_argument("--from", dest="start", metavar="YYYY-MM-DD")
    p.add_argument("--to", dest="end", metavar="YYYY-MM-DD")
    p.add_argument("--by", choices=["week", "month", "quarter", "year"], default="month")
    p.add_argument("--account")
    p.add_argument("--plan", help="FSA plan name (default: the current one)")
    p.add_argument("--top", type=int, default=10, help="how many days `report days` lists")
    p.add_argument("--ma", type=int, default=3, help="moving-average window for `report flow` (default 3)")
    p.add_argument("--as-of", help="pretend today is this date (YYYY-MM-DD)")
    p.set_defaults(fn=cmd_report)

    p = sub.add_parser("serve", help="run the local web interface (opens your browser)")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--no-browser", action="store_true", help="just print the link")
    p.set_defaults(fn=cmd_serve)

    p = sub.add_parser("renormalize", help="recompute merchant keys on existing rows after changing config/normalize.toml")
    p.add_argument("--dry-run", action="store_true", help="show what would change; write nothing")
    p.set_defaults(fn=cmd_renormalize)

    p = sub.add_parser("bank-map", help="load / list the bank-category suggestion map")
    p.add_argument("action", choices=["load", "list"])
    p.set_defaults(fn=cmd_bank_map)

    p = sub.add_parser("fsa", help="add / list FSA plan years (election amount and dates)")
    p.add_argument("action", choices=["add", "list"])
    p.add_argument("name", nargs="?")
    p.add_argument("--start")
    p.add_argument("--end")
    p.add_argument("--election", help="annual election in dollars")
    p.set_defaults(fn=cmd_fsa)

    p = sub.add_parser("categories", help="list / add / rename / type / archive / unarchive / merge")
    p.add_argument("action", choices=["list", "add", "rename", "type", "archive", "unarchive", "merge"])
    p.add_argument("args", nargs="*")
    p.add_argument("--type", choices=cats.TYPES, default="spending")
    p.set_defaults(fn=cmd_categories)

    a = ap.parse_args(argv)
    ctx = Ctx(a.home)
    try:
        a.fn(a, ctx)
    except (ProfileError, imp.ImportProblem) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    except FileNotFoundError as e:
        print(f"error: file not found: {e.filename}", file=sys.stderr)
        return 1
    return 0
