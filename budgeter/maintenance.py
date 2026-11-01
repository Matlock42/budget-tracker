"""Operations on data you already have."""
from __future__ import annotations

import dataclasses
from collections import Counter
from pathlib import Path

from . import engine
from .normalize import Normalizer
from .profiles import load_profiles
from .rules import _norm, load_rules


def renormalize(conn, config_dir, dry_run: bool = False) -> dict:
    """Recompute every merchant key from the stored raw description with the CURRENT normalization config.

    Keys are stored when a file is imported, so fixing config/normalize.toml does not touch rows you already have.
    Categories never change here. Rules written against an old key are handled: where an old key maps to exactly one
    new key the rule is moved to it; anything ambiguous is reported, never guessed.
    """
    config_dir = Path(config_dir)
    base = Normalizer.from_file(config_dir / "normalize.toml")
    profiles, _ = load_profiles(config_dir / "profiles")
    by_profile = {p.name: base.extended(p.normalize) for p in profiles}
    rows = conn.execute("SELECT id, description, merchant_key, profile, amount_cents, account_id, mcc FROM transactions").fetchall()

    changes = []
    for r in rows:
        new = by_profile.get(r["profile"], base).key(r["description"])
        if new != r["merchant_key"]:
            changes.append((r["id"], r["merchant_key"], new))
    pairs = Counter((o, n) for _, o, n in changes)
    new_of = {i: n for i, _, n in changes}

    def matches(rule, use_new: bool) -> int:
        total = 0
        for r in rows:
            key = new_of.get(r["id"], r["merchant_key"]) if use_new else r["merchant_key"]
            if rule.matches({"merchant_key": key, "description": r["description"], "amount_cents": r["amount_cents"],
                             "account_id": r["account_id"], "mcc": r["mcc"]}):
                total += 1
        return total

    migrated, report = [], []
    existing = {r.identity() for r in load_rules(conn, enabled_only=False)}
    for rule in load_rules(conn, enabled_only=False):
        if rule.match_field != "merchant_key":
            continue                                          # description-based rules are not affected
        before = matches(rule, False)
        candidate = rule
        if rule.match_type == "contains":
            targets = {n for (o, n) in pairs if _norm(o) == _norm(rule.pattern)}
            if len(targets) == 1:
                moved = dataclasses.replace(rule, pattern=next(iter(targets)))
                if moved.identity() not in existing:
                    migrated.append((rule.id, rule.pattern, moved.pattern))
                    candidate = moved
        after = matches(candidate, True)
        if before > after:
            report.append({"rule_id": rule.id, "pattern": rule.pattern, "before": before, "after": after})

    out = {"rows": len(rows), "changed": len(changes), "pairs": [(o, n, c) for (o, n), c in pairs.most_common()],
           "migrated": migrated, "affected_rules": report, "engine": None}
    if dry_run:
        return out
    with conn:
        conn.executemany("UPDATE transactions SET merchant_key = ? WHERE id = ?", [(n, i) for i, _, n in changes])
        conn.executemany("UPDATE rules SET pattern = ? WHERE id = ?", [(new, rid) for rid, _, new in migrated])
    s = engine.run(conn)                                       # pending rows get fresh suggestions under the new keys
    out["engine"] = {"targets": s.targets, "categorised": s.categorised, "suggested": s.suggested,
                     "held": s.held, "unresolved": s.unresolved}
    return out
