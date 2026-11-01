"""Fuzzy fallback for rows no rule matched (stdlib difflib; fine for hundreds of merchants).

Conservative by design - a wrong silent categorisation is worse than one extra click:
  * AUTO-apply only when the merchant is near-identical (>= AUTO_RATIO) to one that rules have
    already categorised, and every near-identical candidate agrees on the category.
  * Anything weaker becomes a SUGGESTION that a human confirms in the review queue.
  * Merchants whose history is mixed (Amazon, Target...) are never used as a reference.
"""
from __future__ import annotations

import difflib
from collections import Counter, defaultdict
from dataclasses import dataclass

AUTO_RATIO = 92        # character similarity needed to auto-apply
SUGGEST_RATIO = 80     # character similarity needed to suggest
SUGGEST_TOKENS = 88    # word-set similarity needed to suggest (handles dropped/extra words)
MIN_KEY_LEN = 5        # never fuzzy-match very short keys
MIN_AGREEMENT = 0.9    # share of a reference merchant's history that must agree on one category


def ratio(a: str, b: str) -> float:
    return 100 * difflib.SequenceMatcher(None, a, b, autojunk=False).ratio()


def token_set(a: str, b: str) -> float:
    """Similarity of the *sets* of words; 100 when one key's words are all inside the other's."""
    ta, tb = set(a.split()), set(b.split())
    inter = ta & tb
    if not inter:
        return 0.0
    if ta <= tb or tb <= ta:
        return 100.0
    t0 = " ".join(sorted(inter))
    t1 = " ".join([t0, *sorted(ta - tb)])
    t2 = " ".join([t0, *sorted(tb - ta)])
    return max(ratio(t0, t1), ratio(t0, t2), ratio(t1, t2))


@dataclass
class Hit:
    category_id: int
    ref_key: str
    score: float
    auto: bool

    @property
    def note(self) -> str:
        return f"similar to {self.ref_key} ({self.score:.0f}%)"


def finalize(counts: dict[str, Counter]) -> dict[str, int]:
    """key -> category, keeping only merchants whose history agrees."""
    out = {}
    for key, c in counts.items():
        cat, n = c.most_common(1)[0]
        if n / sum(c.values()) >= MIN_AGREEMENT:
            out[key] = cat
    return out


def reference_counts(conn, exclude_ids=(), extra=()):
    """-> (auto_counts, all_counts): key -> Counter(category).

    auto  : rows categorised by plain rules (no amount/MCC/account constraint, not always-review)
    all   : those plus manual decisions and constrained rules (good enough to *suggest* from)
    extra : in-memory (key, category_id, is_plain_rule) rows from the current apply run
    """
    exclude = set(exclude_ids)
    auto, everything = defaultdict(Counter), defaultdict(Counter)
    q = """SELECT t.id, t.merchant_key k, t.category_id c, t.cat_method m,
                  (r.id IS NULL OR (r.always_review = 0 AND r.min_cents IS NULL AND r.max_cents IS NULL
                                    AND r.account_id IS NULL AND r.mcc IS NULL)) AS plain
           FROM transactions t LEFT JOIN rules r ON r.id = t.rule_id
           WHERE t.category_id IS NOT NULL AND t.needs_review = 0 AND t.cat_method IN ('manual','rule')"""
    for r in conn.execute(q):
        if r["id"] in exclude:
            continue
        everything[r["k"]][r["c"]] += 1
        if r["m"] == "rule" and r["plain"]:
            auto[r["k"]][r["c"]] += 1
    for key, cat, plain in extra:
        everything[key][cat] += 1
        if plain:
            auto[key][cat] += 1
    return auto, everything


def _scan(key: str, ref: dict[str, int], min_score: float):
    """All (score, ref_key) with ratio >= min_score, using difflib's cheap upper bounds first."""
    sm = difflib.SequenceMatcher(None, autojunk=False)
    sm.set_seq2(key)
    found = []
    for k in ref:
        sm.set_seq1(k)
        if sm.real_quick_ratio() * 100 < min_score or sm.quick_ratio() * 100 < min_score:
            continue
        s = sm.ratio() * 100
        if s >= min_score:
            found.append((s, k))
    return sorted(found, reverse=True)


def best_match(key: str, auto_ref: dict[str, int], all_ref: dict[str, int]) -> Hit | None:
    if len(key) < MIN_KEY_LEN:
        return None
    close = _scan(key, auto_ref, AUTO_RATIO)
    if close:
        cats_ = {auto_ref[k] for _, k in close}
        score, k = close[0]
        if len(cats_) == 1:
            return Hit(auto_ref[k], k, score, auto=True)
        return Hit(auto_ref[k], k, score, auto=False)         # near-identical but conflicting: suggest only
    near = _scan(key, all_ref, SUGGEST_RATIO)
    if near:
        return Hit(all_ref[near[0][1]], near[0][1], near[0][0], auto=False)
    best = max(((token_set(key, k), k) for k in all_ref), default=(0, ""))
    if best[0] >= SUGGEST_TOKENS:
        return Hit(all_ref[best[1]], best[1], best[0], auto=False)
    return None
