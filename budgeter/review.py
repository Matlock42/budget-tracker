"""The review queue: unresolved rows grouped by merchant, so 14 King Soopers charges are ONE decision."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from . import categories as cats
from . import engine
from .rules import (Rule, RuleError, _category, add_rule, confirmed_key_categories, find_contradictions,
                    first_match, load_rules, propose_pattern)


@dataclass
class Group:
    key: str
    ids: list[int]
    total_cents: int
    first: str
    last: str
    sample: str
    bank_categories: list[str]
    suggested_id: int | None = None
    suggested_name: str | None = None
    note: str | None = None
    held: bool = False                 # a hold rule applies: every row needs its own decision

    @property
    def n(self) -> int:
        return len(self.ids)


def pending_groups(conn) -> list[Group]:
    names = {c["id"]: c["name"] for c in cats.list_categories(conn, include_archived=True)}
    by_key: dict[str, list] = {}
    for t in conn.execute("SELECT * FROM transactions WHERE category_id IS NULL ORDER BY txn_date, id"):
        by_key.setdefault(t["merchant_key"], []).append(t)
    groups = []
    for key, rows in by_key.items():
        sugg = Counter(t["suggested_category_id"] for t in rows if t["suggested_category_id"])
        sid = sugg.most_common(1)[0][0] if sugg else None
        held = any((t["suggestion_note"] or "").startswith(engine.HELD_PREFIX) for t in rows)
        note = next((t["suggestion_note"] for t in rows if t["suggestion_note"] and (held or t["suggested_category_id"] == sid)), None)
        groups.append(Group(
            key, [t["id"] for t in rows], sum(t["amount_cents"] for t in rows), rows[0]["txn_date"],
            rows[-1]["txn_date"], rows[0]["description"],
            [b for b, _ in Counter(t["bank_category"] for t in rows if t["bank_category"]).most_common(2)],
            sid, names.get(sid), note, held))
    return sorted(groups, key=lambda g: (-g.n, -abs(g.total_cents), g.key))


def propose(conn, key: str, category_id: int) -> str:
    """Pattern to pre-fill in the 'save as rule' box (the user can edit it)."""
    support = {t["merchant_key"] for t in conn.execute("SELECT DISTINCT merchant_key FROM transactions")}
    return propose_pattern(key, confirmed_key_categories(conn), category_id, support)


@dataclass
class Resolved:
    category: str
    rows_set: int
    rule_id: int | None = None
    rule_created: bool = False
    pattern: str | None = None
    also_categorised: int = 0          # other pending rows the new rule (or existing ones) now caught


def resolve_group(conn, key: str, category: str, *, save_rule: bool = True, pattern: str | None = None,
                  match_type: str = "contains", **rule_kw) -> Resolved:
    """Categorise every pending row of one merchant; optionally save the decision as a rule."""
    cat = _category(conn, category)
    rows = conn.execute("SELECT * FROM transactions WHERE category_id IS NULL AND merchant_key = ?", (key,)).fetchall()
    if not rows:
        raise RuleError(f"no pending transactions for {key!r}")
    held_by = [h for h in (first_match(load_rules(conn), t) for t in rows) if h is not None and h.hold]
    if held_by:
        raise RuleError(f"{key!r} is held for manual review (rule #{held_by[0].id}); categorise each row "
                        "on its own with set-category")
    rule = rule_id = None
    created = False
    if save_rule:
        pattern = pattern or propose(conn, key, cat["id"])
        rule = Rule(pattern, cat["id"], match_type=match_type, source="review", **rule_kw)
        if not any(rule.matches(t) for t in rows):
            raise RuleError(f"pattern {pattern!r} doesn't match this merchant ({key!r}) with those conditions")
        rule_id, created = add_rule(conn, rule)
        rule.id = rule_id
    with conn:
        for t in rows:
            via = rule is not None and rule.matches(t)
            conn.execute("UPDATE transactions SET category_id=?, cat_method=?, rule_id=?, needs_review=0,"
                         " suggested_category_id=NULL, suggestion_note=NULL WHERE id=?",
                         (cat["id"], "rule" if via else "manual", rule_id if via else None, t["id"]))
    extra = engine.run(conn).categorised if save_rule else 0
    return Resolved(cat["name"], len(rows), rule_id, created, pattern, extra)


def set_category(conn, ids: list[int], category: str, *, save_rule: bool = False, pattern: str | None = None) -> dict:
    """Override specific transactions. Manual choices are sticky: rules and --reapply never undo them.
    Returns the rules these rows used to follow, so the caller can point out contradictions."""
    cat = _category(conn, category)
    rows = [conn.execute("SELECT * FROM transactions WHERE id = ?", (i,)).fetchone() for i in ids]
    missing = [i for i, r in zip(ids, rows) if r is None]
    if missing:
        raise RuleError(f"no transaction(s) with id {missing}")
    was_rules = Counter(r["rule_id"] for r in rows if r["rule_id"] and r["category_id"] != cat["id"])
    with conn:
        conn.executemany("UPDATE transactions SET category_id=?, cat_method='manual', rule_id=NULL, needs_review=0,"
                         " suggested_category_id=NULL, suggestion_note=NULL WHERE id=?",
                         [(cat["id"], i) for i in ids])
    rule_id = None
    if save_rule:
        key = rows[0]["merchant_key"]
        rule = Rule(pattern or propose(conn, key, cat["id"]), cat["id"], source="review")
        rule_id, _ = add_rule(conn, rule)
        engine.run(conn)
    return {"updated": len(ids), "contradicted_rules": dict(was_rules), "rule_id": rule_id}


def send_back(conn, ids: list[int]) -> int:
    """Return rows to the review queue (e.g. an auto-categorisation you don't trust)."""
    with conn:
        n = conn.executemany("UPDATE transactions SET category_id=NULL, cat_method=NULL, rule_id=NULL, needs_review=1,"
                             " suggested_category_id=NULL, suggestion_note=NULL WHERE id=?", [(i,) for i in ids]).rowcount
    return n


__all__ = ["Group", "pending_groups", "propose", "resolve_group", "set_category", "send_back", "find_contradictions",
           "load_rules"]
