"""Command line interface:  python -m budgeter [--home DIR] <command>"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import categories as cats
from . import importer as imp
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
    print(f"Database ready at {ctx.db_path}" + (f" ({n} categories loaded)" if n else " (already initialised)"))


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
    p.set_defaults(fn=cmd_import)

    p = sub.add_parser("profile-draft", help="guess a profile for an unrecognised file")
    p.add_argument("file")
    p.add_argument("--name", required=True)
    p.add_argument("--out")
    p.add_argument("--skip-rows", type=int, default=0)
    p.add_argument("--force", action="store_true")
    p.set_defaults(fn=cmd_profile_draft)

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
    return 0
