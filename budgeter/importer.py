"""Read a bank CSV through a profile into canonical rows, validate, dedupe, and commit."""
from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from .normalize import Normalizer
from .profiles import Profile
from .transforms import TransformError, cell, parse_money


class ImportProblem(Exception):
    pass


# ------------------------------------------------------------------ reading

def read_table(path, skip_rows: int = 0, delimiter: str = ",") -> tuple[list[str], list[tuple[int, dict]], str]:
    """Tolerant CSV read -> (headers, [(line_no, {header: value})], sha256).

    Handles BOMs, cp1252 files, blank lines, rows with trailing commas (more cells than
    headers) and short rows. Extra non-empty cells are kept as _extra1, _extra2, ...
    """
    raw = Path(path).read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252")
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    for _ in range(skip_rows):
        next(reader, None)
    header_row = next(reader, None)
    if not header_row:
        raise ImportProblem("file is empty")
    headers, seen = [], Counter()
    for i, h in enumerate(header_row):
        h = h.strip() or f"_col{i + 1}"
        seen[h] += 1
        headers.append(h if seen[h] == 1 else f"{h}_{seen[h]}")
    rows = []
    for cells in reader:
        if not any(c.strip() for c in cells):
            continue
        d = {h: (cells[i].strip() if i < len(cells) else "") for i, h in enumerate(headers)}
        for j, c in enumerate(cells[len(headers):], 1):
            if c.strip():
                d[f"_extra{j}"] = c.strip()
        rows.append((reader.line_num, d))
    return headers, rows, hashlib.sha256(raw).hexdigest()


# ------------------------------------------------------------------ mapping

@dataclass(frozen=True)
class AccountRef:
    kind: str    # 'name' (known from file/profile) | 'key' (needs a human name once) | 'prompt'
    value: str
    label: str = ""


@dataclass
class CanonRow:
    line: int
    acct: AccountRef
    txn_date: str
    posted_date: str | None
    description: str
    merchant_key: str
    amount_cents: int
    source_ref: str | None
    bank_category: str | None
    mcc: str | None
    extras: dict


@dataclass
class ParseResult:
    rows: list[CanonRow] = field(default_factory=list)
    errors: list[tuple[int, str]] = field(default_factory=list)
    sign_checked: int = 0
    sign_mismatch: int = 0
    fallbacks: Counter = field(default_factory=Counter)


def _amount(profile: Profile, row: dict) -> tuple[int, bool | None]:
    """-> (signed cents, sign_mismatch or None when no cross-check is possible)."""
    a, d = profile.amount, profile.direction
    if a.debit_col or a.credit_col:
        dv = cell(row, a.debit_col).strip() if a.debit_col else ""
        cv = cell(row, a.credit_col).strip() if a.credit_col else ""
        dc = abs(parse_money(dv)) if dv else 0
        cc = abs(parse_money(cv)) if cv else 0
        if dc and cc:
            raise TransformError("both debit and credit columns have amounts")
        if not (dv or cv):
            raise TransformError("no amount in debit or credit column")
        return (-dc if dc else cc), None
    raw = parse_money(cell(row, a.col))
    if not d:
        return raw, None                      # sign as written: negative = money out
    v = cell(row, d.col).strip().casefold()
    if v in d.debit:
        direction = "debit"
    elif v in d.credit:
        direction = "credit"
    else:
        raise TransformError(f"unrecognized direction value {v!r}")
    signed = -abs(raw) if direction == "debit" else abs(raw)
    mismatch = None
    if a.negative_means and raw != 0:
        mismatch = (raw < 0) != (direction == a.negative_means)
    return signed, mismatch


def _account_ref(profile: Profile, row: dict) -> AccountRef:
    a = profile.account
    if a.source == "constant":
        return AccountRef("name", a.name)
    if a.source == "prompt":
        return AccountRef("prompt", "")
    v = cell(row, a.col).strip()
    if a.source == "column":
        if not v:
            raise TransformError("empty account name")
        return AccountRef("name", v)
    m = re.search(a.key_regex, v)
    if not m:
        raise TransformError(f"account key not found in {a.col!r} with {a.key_regex!r}")
    return AccountRef("key", f"{profile.family}:{m.group(1)}", m.group(1))


def parse_rows(profile: Profile, headers: list[str], rows: list[tuple[int, dict]],
               normalizer: Normalizer) -> ParseResult:
    norm = normalizer.extended(profile.normalize)
    consumed = {c.casefold() for c in profile.referenced_columns()} | {c.casefold() for c in profile.drop}
    res = ParseResult()
    for line, orig in rows:
        row = {k.casefold(): v for k, v in orig.items()}
        try:
            vals: dict[str, str | None] = {}
            order = sorted(profile.fields, key=lambda n: n != "posted_date")  # posted first (fallback target)
            for name in order:
                spec = profile.fields[name]
                v = spec.evaluate(row)
                if v is None and spec.fallback:
                    v = vals.get(spec.fallback)
                    if v is not None:
                        res.fallbacks[name] += 1
                vals[name] = v
            txn = vals.get("txn_date") or vals.get("posted_date")
            if not txn:
                raise TransformError("no date")
            desc = vals.get("description")
            if not desc:
                raise TransformError("empty description")
            cents, mismatch = _amount(profile, row)
            if mismatch is not None:
                res.sign_checked += 1
                res.sign_mismatch += int(mismatch)
            extras = {k: v for k, v in orig.items() if k.casefold() not in consumed and v}
            res.rows.append(CanonRow(
                line, _account_ref(profile, row), txn, vals.get("posted_date"),
                re.sub(r"\s+", " ", desc).strip(), norm.key(desc), cents,
                vals.get("source_ref"), vals.get("bank_category"), vals.get("mcc"), extras))
        except TransformError as e:
            res.errors.append((line, str(e)))
    return res


# --------------------------------------------------------------- validation

@dataclass
class Report:
    errors: list[str] = field(default_factory=list)      # block the import
    warnings: list[str] = field(default_factory=list)
    info: list[str] = field(default_factory=list)


def validate(res: ParseResult, max_error_rate: float = 0.0, today: date | None = None) -> Report:
    r = Report()
    today = today or date.today()
    n_ok, n_err = len(res.rows), len(res.errors)
    total = n_ok + n_err
    if total == 0:
        r.errors.append("file has no data rows")
        return r
    if n_err:
        first = "; ".join(f"line {ln}: {m}" for ln, m in res.errors[:3])
        msg = f"{n_err} of {total} rows could not be parsed ({first})"
        (r.errors if n_err / total > max_error_rate else r.warnings).append(msg)
    if res.sign_checked and res.sign_mismatch:
        msg = (f"direction column and amount sign disagree on {res.sign_mismatch} of {res.sign_checked} rows "
               "- the bank's format may have changed")
        (r.errors if res.sign_mismatch / res.sign_checked > 0.02 else r.warnings).append(msg)
    lo, hi = "2000-01-01", date(today.year + 1, today.month, 1).isoformat()
    odd = sum(not (lo <= x.txn_date <= hi) for x in res.rows)
    if odd:
        msg = f"{odd} rows have dates outside 2000..{hi[:7]} (wrong date format?)"
        (r.errors if odd / max(n_ok, 1) > 0.02 else r.warnings).append(msg)
    for name, n in res.fallbacks.items():
        r.info.append(f"{name}: {n} of {n_ok} rows used the fallback date "
                      f"(no date found in the description)")
    return r


# ----------------------------------------------------------------- accounts

@dataclass
class AccountPlan:
    ref: AccountRef
    account_id: int | None = None
    name: str | None = None        # name to create with (when account_id is None)
    kind: str | None = None

    @property
    def needs_name(self) -> bool:
        return self.account_id is None and not self.name

    def display(self) -> str:
        if self.account_id is not None:
            return self.name or ""
        if self.name:
            return f"{self.name} (new)"
        return f"card ending {self.ref.label} (new - needs a name)" if self.ref.kind == "key" \
            else "(new - needs a name)"


def plan_accounts(conn: sqlite3.Connection, profile: Profile, rows: list[CanonRow],
                  override_name: str | None = None) -> dict[AccountRef, AccountPlan]:
    plans: dict[AccountRef, AccountPlan] = {}
    refs = list(dict.fromkeys(r.acct for r in rows))
    for ref in refs:
        p = AccountPlan(ref, kind=profile.account.kind)
        found = None
        if ref.kind == "key":
            found = conn.execute("SELECT id, name FROM accounts WHERE key = ?", (ref.value,)).fetchone()
        elif ref.kind == "name":
            found = conn.execute("SELECT id, name FROM accounts WHERE name = ?", (ref.value,)).fetchone()
            p.name = ref.value
        if found:
            p.account_id, p.name = found["id"], found["name"]
        plans[ref] = p
    pending = [p for p in plans.values() if p.account_id is None and p.ref.kind in ("key", "prompt")]
    if override_name:
        if len(pending) == 1:
            assign_name(conn, pending[0], override_name)
        elif len(pending) > 1:
            raise ImportProblem("--account can't name several new accounts at once; omit it and answer the prompts")
    return plans


def assign_name(conn, plan: AccountPlan, name: str) -> None:
    """Name a pending account. For prompt-mode files, an existing account name selects it."""
    plan.name = name
    if plan.ref.kind == "prompt":
        row = conn.execute("SELECT id, name FROM accounts WHERE name = ?", (name,)).fetchone()
        if row:
            plan.account_id, plan.name = row["id"], row["name"]


def _ensure_accounts(conn, plans: dict[AccountRef, AccountPlan]) -> None:
    for p in plans.values():
        if p.account_id is not None:
            continue
        if not p.name:
            raise ImportProblem(f"no name given for {p.display()}")
        existing = conn.execute("SELECT id, key FROM accounts WHERE name = ?", (p.name,)).fetchone()
        key = p.ref.value if p.ref.kind == "key" else None
        if existing:
            if key and existing["key"] and existing["key"] != key:
                raise ImportProblem(f"account name {p.name!r} already belongs to a different card")
            if key and not existing["key"]:
                conn.execute("UPDATE accounts SET key = ? WHERE id = ?", (key, existing["id"]))
            p.account_id = existing["id"]
        else:
            cur = conn.execute("INSERT INTO accounts(name, key, kind) VALUES (?,?,?)", (p.name, key, p.kind))
            p.account_id = cur.lastrowid


# ------------------------------------------------------------------- dedupe

def dedupe_keys(rows: list[CanonRow], plans: dict[AccountRef, AccountPlan]) -> list[str]:
    """A bank reference number is the identity when there is one. Otherwise identity is
    account+date+description+amount plus an occurrence counter, so two identical same-day
    charges both survive while re-importing the same file adds nothing."""
    keys, occ = [], Counter()
    for r in rows:
        acct = plans[r.acct].account_id or 0
        if r.source_ref:
            parts = ("ref", acct, r.source_ref, r.amount_cents)
        else:
            base = ("txt", acct, r.posted_date or r.txn_date, r.description, r.amount_cents)
            occ[base] += 1
            parts = base + (occ[base],)
        keys.append(hashlib.sha1("|".join(map(str, parts)).encode()).hexdigest())
    return keys


def preview_dedupe(conn, rows, plans) -> tuple[int, int, int]:
    """-> (would_add, already_in_db, repeated_within_file)"""
    keys = dedupe_keys(rows, plans)
    existing = {r[0] for r in conn.execute("SELECT dedupe_key FROM transactions")}
    seen, new, dup_db, dup_file = set(), 0, 0, 0
    for k in keys:
        if k in seen:
            dup_file += 1
        elif k in existing:
            dup_db += 1
        else:
            new += 1
        seen.add(k)
    return new, dup_db, dup_file


# ------------------------------------------------------------------- commit

def commit(conn: sqlite3.Connection, profile: Profile, res: ParseResult,
           plans: dict[AccountRef, AccountPlan], file_name: str, sha: str) -> dict:
    with conn:                                   # one transaction: all or nothing
        _ensure_accounts(conn, plans)
        keys = dedupe_keys(res.rows, plans)
        cur = conn.execute(
            "INSERT INTO import_log(file_name, file_sha256, profile, profile_version, rows_read, rows_added, rows_duplicate)"
            " VALUES (?,?,?,?,?,0,0)", (file_name, sha, profile.name, profile.version, len(res.rows)))
        import_id = cur.lastrowid
        added = 0
        for r, k in zip(res.rows, keys):
            c = conn.execute(
                "INSERT OR IGNORE INTO transactions(account_id, import_id, txn_date, posted_date, description,"
                " merchant_key, amount_cents, source_ref, bank_category, mcc, extras, profile, dedupe_key)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (plans[r.acct].account_id, import_id, r.txn_date, r.posted_date, r.description, r.merchant_key,
                 r.amount_cents, r.source_ref, r.bank_category, r.mcc, json.dumps(r.extras, sort_keys=True),
                 profile.name, k))
            added += c.rowcount
        dup = len(res.rows) - added
        conn.execute("UPDATE import_log SET rows_added = ?, rows_duplicate = ? WHERE id = ?", (added, dup, import_id))
    return {"import_id": import_id, "added": added, "duplicates": dup}


def previous_import(conn, sha: str):
    return conn.execute("SELECT imported_at, rows_added FROM import_log WHERE file_sha256 = ? "
                        "ORDER BY id DESC LIMIT 1", (sha,)).fetchone()
