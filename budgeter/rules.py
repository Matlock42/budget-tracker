"""Rules: 'if the text contains X (and amount/MCC/account fit), the category is Y'.

When several rules match one transaction, the winner is chosen by
    priority (lower first) -> more constraints -> EARLIEST match position -> longer pattern -> older id
so a specific rule beats a general one without manual ordering. "Earliest position" matters because a
merchant name comes first in a bank description and the city is glued on the end: on
'KING SOOPERS COLORADO SPRICO' a 'KING SOOPERS' rule must beat a 'COLORADO SPRICO' rule.
"""
from __future__ import annotations

import csv
import re
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable

from . import categories as cats
from .transforms import TransformError, parse_money

MIN_PATTERN_LEN = 3
CSV_COLUMNS = ["pattern", "match_type", "field", "category", "min", "max", "mcc", "account",
               "priority", "always_review", "enabled", "source", "note"]


class RuleError(ValueError):
    pass


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s or "").strip().casefold()


@dataclass
class Rule:
    pattern: str
    category_id: int | None             # None = HOLD: match, then force manual review (no category, no suggestion)
    match_type: str = "contains"        # contains | regex
    match_field: str = "merchant_key"   # merchant_key | description
    min_cents: int | None = None        # compared with the transaction's absolute amount
    max_cents: int | None = None
    account_id: int | None = None
    mcc: str | None = None
    priority: int = 100
    always_review: bool = False         # match only *suggests*; a human still confirms
    enabled: bool = True
    source: str = "manual"
    note: str | None = None
    id: int | None = None
    _needle: str = field(default="", init=False, repr=False)
    _rx: re.Pattern | None = field(default=None, init=False, repr=False)

    def __post_init__(self):
        if self.category_id is None:
            self.always_review = True       # a rule with no category can only ever hold rows for review
        if self.match_type not in ("contains", "regex"):
            raise RuleError("match_type must be 'contains' or 'regex'")
        if self.match_field not in ("merchant_key", "description"):
            raise RuleError("field must be 'merchant_key' or 'description'")
        if self.match_type == "regex":
            try:
                self._rx = re.compile(self.pattern, re.I)
            except re.error as e:
                raise RuleError(f"bad regex {self.pattern!r}: {e}") from None
        else:
            self._needle = _norm(self.pattern)
            if len(self._needle) < MIN_PATTERN_LEN:
                raise RuleError(f"pattern {self.pattern!r} is too short (min {MIN_PATTERN_LEN} characters); "
                                "it would match far too much")
        if (self.min_cents is not None and self.max_cents is not None and self.min_cents > self.max_cents):
            raise RuleError("min amount is greater than max amount")

    @property
    def hold(self) -> bool:
        return self.category_id is None

    @property
    def constraints(self) -> int:
        return sum(x is not None for x in (self.min_cents, self.max_cents, self.account_id, self.mcc))

    def sort_key(self):
        return (self.priority, -self.constraints, -len(self.pattern), self.id or 0)

    def match_pos(self, t) -> int | None:
        """Where the pattern matches in the text (None = no match, including failed conditions)."""
        if self.account_id is not None and t["account_id"] != self.account_id:
            return None
        if self.mcc and (t["mcc"] or "") != self.mcc:
            return None
        amt = abs(t["amount_cents"])
        if self.min_cents is not None and amt < self.min_cents:
            return None
        if self.max_cents is not None and amt > self.max_cents:
            return None
        text = t[self.match_field] or ""
        if self.match_type == "regex":
            m = self._rx.search(text)
            return m.start() if m else None
        i = _norm(text).find(self._needle)
        return i if i >= 0 else None

    def matches(self, t) -> bool:
        return self.match_pos(t) is not None

    def identity(self):
        return (self.match_type, self.match_field, _norm(self.pattern) if self.match_type == "contains"
                else self.pattern, self.min_cents, self.max_cents, self.account_id, self.mcc)


def _from_row(r: sqlite3.Row) -> Rule:
    return Rule(r["pattern"], r["category_id"], r["match_type"], r["match_field"], r["min_cents"], r["max_cents"],
                r["account_id"], r["mcc"], r["priority"], bool(r["always_review"]), bool(r["enabled"]),
                r["source"], r["note"], r["id"])


def load_rules(conn, enabled_only=True) -> list[Rule]:
    q = "SELECT * FROM rules" + (" WHERE enabled = 1" if enabled_only else "")
    out = []
    for r in conn.execute(q):
        try:
            out.append(_from_row(r))
        except RuleError:
            continue            # a rule hand-edited into an invalid state is skipped, not fatal
    return sorted(out, key=Rule.sort_key)


def first_match(rules: list[Rule], t) -> Rule | None:
    """The winning rule for a transaction (see module docstring for the ordering)."""
    best = None
    for r in rules:
        pos = r.match_pos(t)
        if pos is None:
            continue
        k = (r.priority, -r.constraints, pos, -len(r.pattern), r.id or 0)
        if best is None or k < best[0]:
            best = (k, r)
    return best[1] if best else None


# ------------------------------------------------------------------ CRUD

def _category(conn, name: str):
    c = cats.get(conn, name)
    if c["archived"]:
        raise RuleError(f"category {name!r} is archived")
    return c


def find_identical(conn, rule: Rule) -> Rule | None:
    """An existing rule with the same pattern and conditions. Raises if it points elsewhere."""
    for ex in load_rules(conn, enabled_only=False):
        if ex.identity() == rule.identity():
            if ex.category_id != rule.category_id:
                raise RuleError(f"rule #{ex.id} already uses pattern {ex.pattern!r} for a different category; "
                                "edit or delete that rule instead")
            return ex
    return None


def add_rule(conn, rule: Rule, *, commit=True) -> tuple[int, bool]:
    """Insert unless an identical rule exists. -> (rule id, created?)"""
    ex = find_identical(conn, rule)
    if ex:
        return ex.id, False
    cur = conn.execute(
        "INSERT INTO rules(pattern, match_type, match_field, category_id, min_cents, max_cents, account_id, mcc,"
        " priority, always_review, enabled, source, note) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (rule.pattern.strip(), rule.match_type, rule.match_field, rule.category_id, rule.min_cents, rule.max_cents,
         rule.account_id, rule.mcc, rule.priority, int(rule.always_review), int(rule.enabled), rule.source, rule.note))
    if commit:
        conn.commit()
    return cur.lastrowid, True


def make_rule(conn, pattern: str, category: str | None, **kw) -> Rule:
    """Build a Rule from human inputs: category by name, account by name, amounts in dollars.
    category=None builds a HOLD rule (matching rows always go to manual review)."""
    cat = _category(conn, category) if category else None
    acct = kw.pop("account", None)
    account_id = None
    if acct:
        row = conn.execute("SELECT id FROM accounts WHERE name = ?", (acct,)).fetchone()
        if not row:
            raise RuleError(f"no account named {acct!r}")
        account_id = row["id"]
    for k in ("min", "max"):
        v = kw.pop(k, None)
        try:
            kw[f"{k}_cents"] = None if v in (None, "") else abs(parse_money(str(v)))
        except TransformError:
            raise RuleError(f"bad {k} amount {v!r}") from None
    return Rule(pattern.strip(), cat["id"] if cat else None, account_id=account_id, **kw)


def set_enabled(conn, rule_id: int, enabled: bool):
    if not conn.execute("UPDATE rules SET enabled = ? WHERE id = ?", (int(enabled), rule_id)).rowcount:
        raise RuleError(f"no rule #{rule_id}")
    conn.commit()


def delete_rule(conn, rule_id: int):
    """Delete a rule; transactions it categorised keep their category (detached from the rule)."""
    with conn:
        conn.execute("UPDATE transactions SET rule_id = NULL WHERE rule_id = ?", (rule_id,))
        if not conn.execute("DELETE FROM rules WHERE id = ?", (rule_id,)).rowcount:
            raise RuleError(f"no rule #{rule_id}")


# ------------------------------------------------------------ preview / checks

@dataclass
class Preview:
    matches: list                      # sqlite rows
    pending: int
    settled_by_category: Counter       # category name -> count of already-confirmed rows
    contradicts: list                  # confirmed rows in a *different* category than the rule's


def preview_rule(conn, rule: Rule) -> Preview:
    names = {c["id"]: c["name"] for c in cats.list_categories(conn, include_archived=True)}
    rows = [t for t in conn.execute("SELECT * FROM transactions") if rule.matches(t)]
    settled = Counter(names[t["category_id"]] for t in rows if t["category_id"])
    bad = [] if rule.hold else [t for t in rows if t["category_id"] and t["category_id"] != rule.category_id]
    return Preview(rows, sum(t["category_id"] is None for t in rows), settled, bad)


def find_contradictions(conn) -> list[tuple[Rule, list]]:
    """Enabled rules that match rows a human put in a different category (manual overrides)."""
    out = []
    manual = [t for t in conn.execute("SELECT * FROM transactions WHERE cat_method = 'manual'")]
    for r in load_rules(conn):
        if r.always_review:
            continue
        bad = [t for t in manual if r.matches(t) and t["category_id"] != r.category_id]
        if bad:
            out.append((r, bad))
    return out


# ------------------------------------------------------------ pattern proposal

def propose_pattern(key: str, key_cats: dict[str, set], category_id: int, support_keys: Iterable[str]) -> str:
    """Suggest how general a rule for `key` can safely be.

    One example is not evidence for generalising, so the full key is the default. A shorter
    word-prefix is proposed only if it
      (1) has at least two words and 5 characters (one word like 'COLORADO' is as likely to be a
          location tail glued onto other merchants as a merchant name),
      (2) is shared by at least two distinct keys (real variants of the same merchant), and
      (3) never appears in history under a different category.
    The LONGEST prefix that qualifies wins, e.g. 'KING SOOPERS BAPTIST RD' + 'KING SOOPERS VINE ST'
    -> 'KING SOOPERS'.
    """
    tokens = key.split()
    support = set(support_keys) | {key}

    def under(k, p):
        return k == p or k.startswith(p + " ")

    for n in range(len(tokens) - 1, 1, -1):
        p = " ".join(tokens[:n])
        if len(p) < 5:
            break                                   # shorter prefixes only get shorter
        if sum(under(k, p) for k in support) < 2:
            continue
        if any(under(k, p) and cs != {category_id} for k, cs in key_cats.items()):
            continue
        return p
    return key


def confirmed_key_categories(conn) -> dict[str, set]:
    d: dict[str, set] = defaultdict(set)
    for r in conn.execute("SELECT merchant_key, category_id FROM transactions WHERE category_id IS NOT NULL"):
        d[r["merchant_key"]].add(r["category_id"])
    return d


# ------------------------------------------------------------------ CSV I/O

def export_csv(conn, path) -> int:
    names = {c["id"]: c["name"] for c in cats.list_categories(conn, include_archived=True)}
    accts = {a["id"]: a["name"] for a in conn.execute("SELECT id, name FROM accounts")}
    rules = load_rules(conn, enabled_only=False)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, CSV_COLUMNS)
        w.writeheader()
        for r in sorted(rules, key=lambda r: r.id or 0):
            w.writerow({"pattern": r.pattern, "match_type": r.match_type, "field": r.match_field,
                        "category": names[r.category_id] if r.category_id else "",
                        "min": "" if r.min_cents is None else f"{r.min_cents / 100:.2f}",
                        "max": "" if r.max_cents is None else f"{r.max_cents / 100:.2f}",
                        "mcc": r.mcc or "", "account": accts.get(r.account_id, ""), "priority": r.priority,
                        "always_review": int(r.always_review), "enabled": int(r.enabled),
                        "source": r.source, "note": r.note or ""})
    return len(rules)


def import_csv(conn, path, default_source="import") -> dict:
    """All-or-nothing: any bad row aborts the whole import and nothing is written."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
    if not rows or "pattern" not in (reader.fieldnames or []) or "category" not in reader.fieldnames:
        raise RuleError("rules CSV needs at least 'pattern' and 'category' columns (blank category = hold for review)")
    built, errors = [], []
    for i, r in enumerate(rows, start=2):
        r = {k: (v or "").strip() for k, v in r.items() if k}
        if not r.get("pattern"):
            continue
        try:
            built.append(make_rule(
                conn, r["pattern"], r["category"] or None,
                match_type=r.get("match_type") or "contains", match_field=r.get("field") or "merchant_key",
                min=r.get("min"), max=r.get("max"), mcc=r.get("mcc") or None, account=r.get("account") or None,
                priority=int(r.get("priority") or 100),
                always_review=r.get("always_review", "") in ("1", "true", "yes", "y"),
                enabled=r.get("enabled", "1") not in ("0", "false", "no", "n"),
                source=r.get("source") or default_source, note=r.get("note") or None))
        except (RuleError, cats.CategoryError, ValueError) as e:
            errors.append(f"line {i} ({r.get('pattern')!r}): {e}")
    if errors:
        raise RuleError("nothing imported:\n  " + "\n  ".join(errors))
    created = skipped = 0
    with conn:
        for rule in built:
            _, new = add_rule(conn, rule, commit=False)
            created += new
            skipped += not new
    return {"created": created, "skipped_duplicates": skipped}
