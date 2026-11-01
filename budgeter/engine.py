"""Apply rules (then the fuzzy fallback) to transactions that still need a category.

State model on `transactions`:
    category_id set      -> confirmed (cat_method: rule | fuzzy | manual)
    category_id NULL     -> Unreviewed; suggested_category_id may hold a pending guess
Manual decisions are never overwritten, not even by --reapply.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from . import bankmap, fuzzy
from .rules import first_match, load_rules


HELD_PREFIX = "held for manual review"


@dataclass
class Assign:
    txn_id: int
    category_id: int | None = None
    method: str | None = None
    rule_id: int | None = None
    needs_review: int = 1
    suggested_id: int | None = None
    note: str | None = None


@dataclass
class Summary:
    targets: int = 0
    by_rule: Counter = field(default_factory=Counter)
    fuzzy_auto: int = 0
    suggested: int = 0
    held: int = 0
    unresolved: int = 0
    assignments: list = field(default_factory=list)

    @property
    def categorised(self) -> int:
        return sum(self.by_rule.values()) + self.fuzzy_auto


def compute(conn, reapply: bool = False, use_fuzzy: bool = True) -> Summary:
    cond = "category_id IS NULL"
    if reapply:
        cond += " OR cat_method IN ('rule','fuzzy')"
    targets = conn.execute(f"SELECT * FROM transactions WHERE {cond}").fetchall()
    rules = load_rules(conn)
    s = Summary(targets=len(targets))
    assigns: dict[int, Assign] = {}
    leftovers = []
    extra = []                                   # rule results feed the fuzzy reference
    for t in targets:
        r = first_match(rules, t)
        if r is None:
            leftovers.append(t)
            assigns[t["id"]] = Assign(t["id"])
        elif r.hold:
            assigns[t["id"]] = Assign(t["id"], note=f"{HELD_PREFIX} (rule #{r.id}: {r.pattern})")
            s.held += 1
        elif r.always_review:
            assigns[t["id"]] = Assign(t["id"], suggested_id=r.category_id, note=f"rule #{r.id}: {r.pattern} (always review)")
            s.suggested += 1
        else:
            assigns[t["id"]] = Assign(t["id"], r.category_id, "rule", r.id, 0)
            s.by_rule[r.id] += 1
            extra.append((t["merchant_key"], r.category_id, r.constraints == 0))
    if use_fuzzy and leftovers:
        auto_c, all_c = fuzzy.reference_counts(conn, exclude_ids=[t["id"] for t in targets], extra=extra)
        all_ref = fuzzy.finalize(all_c)
        # a merchant may seed auto-apply only if its WHOLE history agrees, not just its rule-made rows
        auto_ref = {k: c for k, c in fuzzy.finalize(auto_c).items() if all_ref.get(k) == c}
        cache: dict[str, fuzzy.Hit | None] = {}
        for t in leftovers:
            k = t["merchant_key"]
            if k not in cache:
                cache[k] = fuzzy.best_match(k, auto_ref, all_ref)
            hit = cache[k]
            if hit is None:
                continue
            if hit.auto:
                assigns[t["id"]] = Assign(t["id"], hit.category_id, "fuzzy", None, 0, None, hit.note)
                s.fuzzy_auto += 1
            else:
                assigns[t["id"]] = Assign(t["id"], suggested_id=hit.category_id, note=hit.note)
                s.suggested += 1
    bank = bankmap.mapping(conn)
    if bank:
        for t in leftovers:                      # last resort, and only a suggestion
            a = assigns[t["id"]]
            cid = bank.get((t["bank_category"] or "").casefold())
            if cid and a.category_id is None and a.suggested_id is None:
                a.suggested_id, a.note = cid, f"bank category: {t['bank_category']}"
                s.suggested += 1
    s.assignments = list(assigns.values())
    s.unresolved = sum(a.category_id is None for a in s.assignments)
    return s


def write(conn, s: Summary) -> None:
    with conn:
        conn.executemany(
            "UPDATE transactions SET category_id=?, cat_method=?, rule_id=?, needs_review=?,"
            " suggested_category_id=?, suggestion_note=? WHERE id=?",
            [(a.category_id, a.method, a.rule_id, a.needs_review, a.suggested_id, a.note, a.txn_id)
             for a in s.assignments])


def run(conn, reapply: bool = False, use_fuzzy: bool = True, dry_run: bool = False) -> Summary:
    s = compute(conn, reapply, use_fuzzy)
    if not dry_run:
        write(conn, s)
    return s
