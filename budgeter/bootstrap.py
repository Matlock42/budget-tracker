"""Turn your hand-labelled history into rules (no model training).

Reads the old category label kept in each row's `extras` by the legacy-seed profile, maps it onto
the current category list through config/label_map.toml, and then:
  * assigns your own historic labels to those rows (they are your decisions, not predictions),
  * writes a rule for every merchant whose labels agree (generalised only when the evidence supports it),
  * REPORTS - and never guesses - labels with no mapping, and merchants whose labels disagree.
"""
from __future__ import annotations

import json
import tomllib
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from . import categories as cats
from . import engine
from .rules import Rule, RuleError, add_rule, first_match, load_rules, propose_pattern

AGREEMENT = 0.9


@dataclass
class Report:
    rows_with_label: int = 0
    rows_assigned: int = 0
    rules_new: list = field(default_factory=list)        # (pattern, category, merchants covered)
    rules_existing: int = 0
    refined: int = 0                                     # coarse income labels settled by a specific income rule
    unmapped: dict = field(default_factory=dict)         # label -> (rows, sample merchant keys)
    ambiguous: list = field(default_factory=list)        # (key, {category: (n, min$, max$)})
    engine_summary: object = None


def load_label_map(path) -> dict[str, str]:
    p = Path(path)
    if not p.exists():
        return {}
    d = tomllib.loads(p.read_text(encoding="utf-8")).get("labels", {})
    return {k.strip().casefold(): (v or "").strip() for k, v in d.items()}


def bootstrap(conn, label_map: dict[str, str], profile: str = "legacy-seed", label_key: str = "Category",
              dry_run: bool = False) -> Report:
    active = {c["name"].casefold(): c for c in cats.list_categories(conn)}
    bad = sorted({v for v in label_map.values() if v and v.casefold() not in active})
    if bad:
        raise RuleError(f"label map points at categories that don't exist (or are archived): {bad}")

    rows = conn.execute("SELECT * FROM transactions WHERE profile = ?", (profile,)).fetchall()
    rep = Report()
    labelled = []
    for t in rows:
        label = json.loads(t["extras"]).get(label_key)
        if label:
            labelled.append((t, label))
    if not labelled:
        raise RuleError(f"no rows from profile {profile!r} carry a {label_key!r} label - nothing to bootstrap from")
    rep.rows_with_label = len(labelled)

    resolved = []                                       # (txn row, category row)
    unmapped = defaultdict(lambda: [0, Counter()])
    for t, label in labelled:
        name = label_map.get(label.strip().casefold())
        if name is None:
            name = label.strip() if label.strip().casefold() in active else ""   # label already is a category name
        if not name:
            unmapped[label][0] += 1
            unmapped[label][1][t["merchant_key"]] += 1
            continue
        resolved.append((t, active[name.casefold()]))
    rep.unmapped = {k: (v[0], [m for m, _ in v[1].most_common(4)]) for k, v in sorted(unmapped.items())}

    by_key: dict[str, Counter] = defaultdict(Counter)
    amounts: dict[str, dict[int, list]] = defaultdict(lambda: defaultdict(list))
    for t, c in resolved:
        by_key[t["merchant_key"]][c["id"]] += 1
        amounts[t["merchant_key"]][c["id"]].append(abs(t["amount_cents"]))
    names = {c["id"]: c["name"] for c in active.values()}
    key_cats = {k: set(c) for k, c in by_key.items()}
    consistent = {}
    for k, c in by_key.items():
        top, n = c.most_common(1)[0]
        if n / sum(c.values()) >= AGREEMENT:
            consistent[k] = top
        else:
            rep.ambiguous.append((k, {names[cid]: (len(a), min(a) / 100, max(a) / 100)
                                       for cid, a in amounts[k].items()}))
    rep.ambiguous.sort(key=lambda x: -sum(v[0] for v in x[1].values()))

    wanted: dict[tuple, list] = {}                      # (pattern, category_id) -> merchants covered
    for k, cid in sorted(consistent.items()):
        p = propose_pattern(k, key_cats, cid, by_key.keys())
        wanted.setdefault((p.casefold(), cid, p), []).append(k)
    # drop a pattern that is already covered by a shorter wanted pattern in the same category
    merged: dict[tuple, list] = {}
    for (cf, cid, p), keys in sorted(wanted.items(), key=lambda kv: len(kv[0][0])):
        host = next((k for k in merged if k[1] == cid and f" {k[0]} " in f" {cf} "), None)
        if host:
            merged[host] += keys
        else:
            merged[(cf, cid, p)] = list(keys)
    wanted = merged
    existing = {r.identity() for r in load_rules(conn, enabled_only=False)}
    new_rules = []
    for (_, cid, p), keys in wanted.items():
        rule = Rule(p, cid, source="bootstrap", note=f"from {profile} history")
        if rule.identity() in existing:
            rep.rules_existing += 1
        else:
            new_rules.append(rule)
            rep.rules_new.append((p, names[cid], len(keys)))
    rep.rules_new.sort(key=lambda x: (-x[2], x[0]))
    rep.rows_assigned = sum(t["category_id"] is None for t, _ in resolved)
    if dry_run:
        return rep

    with conn:
        for r in new_rules:
            add_rule(conn, r, commit=False)
    rules = load_rules(conn)
    types = {c["id"]: c["type"] for c in active.values()}
    with conn:
        for t, c in resolved:
            if t["category_id"] is not None:
                continue                                 # already decided (earlier bootstrap or a manual edit)
            hit = first_match(rules, t)
            # An old "Income" label covered pay and interest alike. When a specific income rule matches
            # (INTEREST DEPOSIT -> Interest), it knows more than the coarse label does.
            if (hit is not None and not hit.always_review and hit.category_id not in (None, c["id"])
                    and types.get(hit.category_id) == "income" and c["type"] == "income"):
                c = {"id": hit.category_id}
                rep.refined += 1
            via = hit is not None and not hit.always_review and hit.category_id == c["id"]
            conn.execute("UPDATE transactions SET category_id=?, cat_method=?, rule_id=?, needs_review=0,"
                         " suggested_category_id=NULL, suggestion_note=NULL WHERE id=?",
                         (c["id"], "rule" if via else "manual", hit.id if via else None, t["id"]))
    rep.engine_summary = engine.run(conn)               # new rules also cover rows from other imports
    return rep
