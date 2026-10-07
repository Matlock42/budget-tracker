"""Guess a profile from an unfamiliar file (the 'bank changed its format again' case).

Uses header names plus what the values look like. The result is a *draft* TOML the user
reviews; the same guesser will back the mapping wizard in the UI.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .transforms import TransformError, parse_date, parse_money

DATE_FMTS = ["%Y-%m-%d", "%m/%d/%Y", "%m/%d/%y", "%Y/%m/%d", "%m-%d-%Y", "%d-%b-%Y", "%b %d, %Y"]
DEBIT_WORDS = {"debit", "dr", "d"}
CREDIT_WORDS = {"credit", "cr", "c"}
_MONEY_LIKE = re.compile(r"^\(?-?\s*[$€£]?\s*-?[\d,]+\.\d{1,2}\)?-?$")


@dataclass
class ColInfo:
    n: int
    date_fmt: str | None
    money: bool
    flag: bool
    uniq: float
    avg_len: float
    distinct: list[str]


def _analyze(vals: list[str]) -> ColInfo:
    vals = [v for v in vals if v]
    n = len(vals)
    if not n:
        return ColInfo(0, None, False, False, 0.0, 0.0, [])
    date_fmt = None
    for f in DATE_FMTS:
        ok = 0
        for v in vals:
            try:
                parse_date(v, [f])
                ok += 1
            except TransformError:
                pass
        if ok / n >= 0.95:
            date_fmt = f
            break
    money = sum(bool(_MONEY_LIKE.match(v)) for v in vals) / n >= 0.9
    distinct = sorted(set(vals))
    folded = {v.casefold() for v in distinct}
    flag = folded <= (DEBIT_WORDS | CREDIT_WORDS) and len(folded) >= 1
    return ColInfo(n, date_fmt, money, flag, len(set(vals)) / n, sum(map(len, vals)) / n, distinct)


def _q(s: str) -> str:
    return json.dumps(s)


def guess_profile(headers: list[str], rows: list[tuple[int, dict]], name: str,
                  source_file: str = "") -> tuple[str, list[str]]:
    """-> (draft TOML text, notes for the human)"""
    notes: list[str] = []
    sample = [r for _, r in rows[:300]]
    info = {h: _analyze([r.get(h, "").strip() for r in sample]) for h in headers}
    used: set[str] = set()
    low = {h: h.casefold() for h in headers}

    # --- PII to drop
    drop = [h for h in headers if re.search(r"card\s*holder|holder name|customer|owner", low[h])]

    # --- account
    acct_lines = ['[account]']
    name_col = next((h for h in headers if re.search(r"account", low[h]) and re.search(r"name", low[h])), None)
    num_col = next((h for h in headers if re.search(r"account", low[h]) and re.search(r"number|no\b|num|#", low[h])), None)
    if name_col:
        acct_lines += ['source = "column"', f"col = {_q(name_col)}"]
        used.add(name_col)
    elif num_col:
        acct_lines += ['source = "keyed"', f"col = {_q(num_col)}", "key_regex = '(\\d{4})\\s*$'"]
        used.add(num_col)
        notes.append("Account is taken from the last 4 digits of the account number; you'll be asked to name each card once.")
    else:
        acct_lines += ['source = "prompt"']
        notes.append("No account column found: you'll be asked which account the file belongs to at import time.")

    # --- direction flag
    flag_col = next((h for h in headers if info[h].flag and (len(info[h].distinct) >= 2 or
                     re.search(r"type|debit|credit|dr", low[h]))), None)
    # --- amount
    money = [h for h in headers if info[h].money and "balance" not in low[h]]
    deb = next((h for h in money if re.search(r"debit|withdraw", low[h])), None)
    cred = next((h for h in money if re.search(r"credit|deposit", low[h])), None)
    amount_lines = ["[amount]"]
    dir_lines: list[str] = []
    if deb and cred and deb != cred:
        amount_lines += [f"debit_col = {_q(deb)}", f"credit_col = {_q(cred)}"]
        used |= {deb, cred}
        flag_col = None
    else:
        amt = next((h for h in money if "amount" in low[h]), money[0] if money else None)
        if not amt:
            notes.append("!! Could not find an amount column - edit [amount] by hand.")
            amt = "FIXME"
        amount_lines.append(f"col = {_q(amt)}")
        used.add(amt)
        if flag_col:
            used.add(flag_col)
            ds = [v for v in info[flag_col].distinct if v.casefold() in DEBIT_WORDS]
            cs = [v for v in info[flag_col].distinct if v.casefold() in CREDIT_WORDS]
            dir_lines = ["[direction]", f"col = {_q(flag_col)}",
                         f"debit = [{', '.join(map(_q, ds))}]", f"credit = [{', '.join(map(_q, cs))}]"]
            # infer which direction a *written* negative sign means
            neg_dirs = set()
            for r in sample:
                try:
                    if parse_money(r.get(amt, "")) < 0:
                        neg_dirs.add("debit" if r.get(flag_col, "").strip().casefold() in DEBIT_WORDS else "credit")
                except TransformError:
                    pass
            if len(neg_dirs) == 1:
                amount_lines.append(f'negative_means = "{neg_dirs.pop()}"')
            elif neg_dirs:
                notes.append("Amounts carry signs that don't line up with the direction column - check [amount].")
        else:
            notes.append("No debit/credit column: the amount's own sign is used (negative = money out). "
                         "Verify this against the preview.")

    # --- dates
    dates = [h for h in headers if info[h].date_fmt]
    posted = next((h for h in dates if re.search(r"post|process|settle|clear", low[h])), None)
    txn = next((h for h in dates if h != posted), None)
    field_lines: list[str] = []
    for fname, col in (("txn_date", txn), ("posted_date", posted)):
        if col:
            field_lines += [f"[fields.{fname}]", f"col = {_q(col)}", 'parse = "date"', f"fmt = {_q(info[col].date_fmt)}", ""]
            used.add(col)
    if not dates:
        notes.append("!! No date column recognised - add [fields.txn_date] by hand.")

    # --- description
    def desc_score(h):
        if h in used or info[h].date_fmt or info[h].money or info[h].flag or "mcc" in low[h]:
            return -1
        w = 3 if "description" in low[h] else 2 if re.search(r"merchant|payee|memo|detail|name", low[h]) else 1
        return w * 1000 + info[h].avg_len
    desc = max(headers, key=desc_score)
    if desc_score(desc) < 0:
        notes.append("!! No description column found - edit [fields.description] by hand.")
    else:
        field_lines += ["[fields.description]", f"col = {_q(desc)}", 'clean = ["collapse_ws"]', ""]
        used.add(desc)

    # --- optional fields
    ref = next((h for h in headers if h not in used and re.search(r"\bref|reference|trans(action)?\s*id|confirmation", low[h])
                and info[h].uniq >= 0.95 and not info[h].money and not info[h].date_fmt), None)
    if ref:
        field_lines += ["[fields.source_ref]", f"col = {_q(ref)}", 'clean = ["strip"]', ""]
        used.add(ref)
    cat = next((h for h in headers if h not in used and re.search(r"category", low[h])), None)
    if cat:
        field_lines += ["[fields.bank_category]", f"col = {_q(cat)}", ""]
        used.add(cat)
        notes.append(f"{cat!r} is stored as the bank's category - a hint only, never auto-applied.")
    mcc = next((h for h in headers if h not in used and "mcc" in low[h] and "desc" not in low[h]), None)
    if mcc:
        field_lines += ["[fields.mcc]", f"col = {_q(mcc)}", ""]
        used.add(mcc)

    referenced = [h for h in headers if h in used]
    out = [f"# Drafted by `budgeter profile-draft` from {source_file or 'a sample file'}. REVIEW BEFORE USE.",
           f"name = {_q(name)}", "version = 1", f"detect_headers = [{', '.join(map(_q, referenced))}]"]
    if drop:
        out.append(f"drop = [{', '.join(map(_q, drop))}]")
        notes.append(f"Columns that look like personal names are dropped and never stored: {', '.join(drop)}")
    out += ["", *acct_lines, "", *field_lines, *amount_lines, ""]
    if dir_lines:
        out += [*dir_lines, ""]
    rest = [h for h in headers if h not in used and h not in drop]
    if rest:
        notes.append(f"Unmapped columns kept under 'extras': {', '.join(rest)}")
    return "\n".join(out), notes
