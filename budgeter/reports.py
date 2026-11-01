"""The numbers behind every view: period totals, medical vs FSA, anomalies, transfer pairing.

Conventions (one place, so every screen agrees):
  * amounts are signed cents: money out is negative.
  * SPENDING categories report positive = money out (refunds net against it).
  * INCOME categories report positive = money in. FSA reimbursements are income, in their own category.
  * TRANSFER categories are excluded from every total; they get their own pairing check.
  * Rows with no category are "Unreviewed" and are never folded into a real category.
  * Periods use txn_date (the real purchase/effective date), not the bank's processed date.
"""
from __future__ import annotations

import statistics
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import categories as cats

MEDICAL = "Medical/Wellbeing"
FSA = "FSA Reimbursement"


class ReportError(ValueError):
    pass


def _period(d: str, group: str) -> str:
    if group == "week":                       # ISO week, labelled by its Monday
        x = date.fromisoformat(d)
        return (x - timedelta(days=x.weekday())).isoformat()
    if group == "year":
        return d[:4]
    if group == "quarter":
        return f"{d[:4]}-Q{(int(d[5:7]) - 1) // 3 + 1}"
    if group == "month":
        return d[:7]
    raise ReportError("group must be week, month, quarter or year")


def _rows(conn, start=None, end=None, account=None):
    q = ("SELECT t.*, c.name AS cat_name, c.type AS cat_type, a.name AS acct FROM transactions t"
         " LEFT JOIN categories c ON c.id = t.category_id JOIN accounts a ON a.id = t.account_id WHERE 1=1")
    params = []
    for cond, v in ((" AND t.txn_date >= ?", start), (" AND t.txn_date <= ?", end), (" AND a.name = ?", account)):
        if v:
            q += cond
            params.append(v)
    return conn.execute(q + " ORDER BY t.txn_date, t.id", params).fetchall()


def _oriented(t) -> tuple[str, int]:
    """-> (kind, cents) with the orientation described in the module docstring."""
    ty = t["cat_type"]
    if ty is None:
        return "unreviewed", -t["amount_cents"]
    if ty == "spending":
        return "spending", -t["amount_cents"]
    return ty, t["amount_cents"]


# ------------------------------------------------------------------ totals

@dataclass
class Line:
    period: str
    category: str
    type: str
    cents: int


def by_period(conn, start=None, end=None, group="month", account=None) -> list[Line]:
    """Totals per period and category (transfers excluded)."""
    acc: dict[tuple, int] = defaultdict(int)
    for t in _rows(conn, start, end, account):
        kind, cents = _oriented(t)
        if kind == "transfer":
            continue
        acc[(_period(t["txn_date"], group), t["cat_name"] or "Unreviewed", kind)] += cents
    return [Line(p, c, k, v) for (p, c, k), v in sorted(acc.items())]


def summary(conn, start=None, end=None, account=None) -> dict:
    s = dict(income=0, spending=0, unreviewed_out=0, unreviewed_in=0, unreviewed_count=0,
             transfer_count=0, count=0, first=None, last=None, income_by_category={})
    for t in _rows(conn, start, end, account):
        kind, cents = _oriented(t)
        s["count"] += 1
        s["first"] = s["first"] or t["txn_date"]
        s["last"] = t["txn_date"]
        if kind == "transfer":
            s["transfer_count"] += 1
        elif kind == "income":
            s["income"] += cents
            s["income_by_category"][t["cat_name"]] = s["income_by_category"].get(t["cat_name"], 0) + cents
        elif kind == "spending":
            s["spending"] += cents
        else:
            s["unreviewed_count"] += 1
            s["unreviewed_out" if t["amount_cents"] < 0 else "unreviewed_in"] += abs(t["amount_cents"])
    s["net"] = s["income"] + s["unreviewed_in"] - s["spending"] - s["unreviewed_out"]
    return s


# ---------------------------------------------------------------- dashboard data

def _periods_between(first: str, last: str, group: str) -> list[str]:
    """Every period from first to last (gaps included), so lines don't skip empty weeks or months."""
    if group == "week":
        out, d = [], date.fromisoformat(first)
        while d.isoformat() <= last:
            out.append(d.isoformat())
            d += timedelta(days=7)
        return out
    if group == "month":
        out, m = [], first
        while m <= last:
            out.append(m)
            m = _month_add(m, 1)
        return out
    return sorted({first, last})


def flow(conn, group="month", start=None, end=None, account=None) -> list[dict]:
    """Per period: income, expenses and net, with gaps zero-filled. Rows with no category are included
    (money in and out are real) so nothing disappears from the picture; `unreviewed` says how much."""
    acc: dict[str, dict] = {}
    for t in _rows(conn, start, end, account):
        kind, cents = _oriented(t)
        if kind == "transfer":
            continue
        p = acc.setdefault(_period(t["txn_date"], group), dict(income=0, expenses=0, unreviewed=0))
        if kind == "income":
            p["income"] += cents
        elif kind == "spending":
            p["expenses"] += cents
        else:
            p["unreviewed"] += abs(t["amount_cents"])
            p["income" if t["amount_cents"] > 0 else "expenses"] += abs(t["amount_cents"])
    if not acc:
        return []
    out = []
    for p in _periods_between(min(acc), max(acc), group):
        v = acc.get(p, dict(income=0, expenses=0, unreviewed=0))
        net = v["income"] - v["expenses"]
        # savings rate = net / income, in percent. With no income it is undefined (None), not 0%.
        out.append(dict(period=p, **v, net=net, savings_rate=(100 * net / v["income"]) if v["income"] > 0 else None))
    return out


def moving_average(values: list[float], window: int) -> list[float | None]:
    """Trailing average; None until there are `window` points (never a misleading partial average)."""
    if window < 1:
        raise ReportError("moving-average window must be at least 1")
    return [None if i + 1 < window else sum(values[i + 1 - window:i + 1]) / window for i in range(len(values))]


def category_series(conn, group="month", start=None, end=None, top=5, categories=None, account=None):
    """Spending per period for the top-N categories (or the ones you choose). -> (periods, {category: [cents]})"""
    by: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    active: set[str] = set()                      # every period with any non-transfer activity: shared x-axis
    for t in _rows(conn, start, end, account):
        if t["cat_type"] == "transfer":
            continue
        active.add(_period(t["txn_date"], group))
        if t["cat_type"] == "spending":
            by[t["cat_name"]][_period(t["txn_date"], group)] += -t["amount_cents"]
    if not active:
        return [], {}
    periods = _periods_between(min(active), max(active), group)
    chosen = list(categories) if categories else [c for c, _ in sorted(by.items(), key=lambda kv: -sum(kv[1].values()))[:top]]
    return periods, {c: [by[c].get(p, 0) for p in periods] for c in chosen if c in by}


def movers(conn, group, current: str, previous: str, account=None) -> list[dict]:
    """Per spending category: this period vs the previous one (the 'ticker'). Sorted by size of change."""
    cur: dict[str, int] = defaultdict(int)
    prev: dict[str, int] = defaultdict(int)
    for t in _rows(conn, account=account):
        if t["cat_type"] != "spending":
            continue
        p = _period(t["txn_date"], group)
        if p == current:
            cur[t["cat_name"]] += -t["amount_cents"]
        elif p == previous:
            prev[t["cat_name"]] += -t["amount_cents"]
    out = []
    for c in set(cur) | set(prev):
        a, b = cur.get(c, 0), prev.get(c, 0)
        pct = None if b == 0 else round(100 * (a - b) / b, 1)
        out.append(dict(category=c, current=a, previous=b, change=a - b, pct=pct,
                        direction="new" if b == 0 and a else "flat" if a == b else "up" if a > b else "down"))
    return sorted(out, key=lambda r: -abs(r["change"]))


def top_merchants(conn, start=None, end=None, n=8, account=None) -> list[dict]:
    """Where the money went: outflows by merchant (spending categories and unreviewed rows)."""
    agg: dict[str, list] = defaultdict(lambda: [0, 0])
    for t in _rows(conn, start, end, account):
        if t["amount_cents"] < 0 and t["cat_type"] in ("spending", None):
            agg[t["merchant_key"]][0] += -t["amount_cents"]
            agg[t["merchant_key"]][1] += 1
    return [dict(merchant=k, cents=v[0], count=v[1]) for k, v in sorted(agg.items(), key=lambda kv: -kv[1][0])[:n]]


# --------------------------------------------------------------- medical / FSA

def medical_fsa(conn, start=None, end=None, account=None, expense=MEDICAL, fsa=FSA) -> dict:
    """What care cost (gross), what the FSA paid back, and what you actually bore (net)."""
    gross = reimbursed = 0
    for t in _rows(conn, start, end, account):
        if t["cat_name"] == expense:
            gross -= t["amount_cents"]
        elif t["cat_name"] == fsa:
            reimbursed += t["amount_cents"]
    return {"gross": gross, "reimbursed": reimbursed, "net": gross - reimbursed}


def add_fsa_plan(conn, name: str, start: str, end: str, election_dollars) -> int:
    from .transforms import TransformError, parse_money
    try:
        cents = abs(parse_money(str(election_dollars)))
        date.fromisoformat(start), date.fromisoformat(end)
    except (TransformError, ValueError):
        raise ReportError("plan needs ISO dates (YYYY-MM-DD) and a dollar election") from None
    if end < start or cents <= 0:
        raise ReportError("plan end must not precede start, and the election must be positive")
    try:
        cur = conn.execute("INSERT INTO fsa_plans(name, start_date, end_date, election_cents) VALUES (?,?,?,?)",
                           (name, start, end, cents))
    except Exception as e:
        raise ReportError(f"could not add plan {name!r}: {e}") from None
    conn.commit()
    return cur.lastrowid


def fsa_plans(conn):
    return conn.execute("SELECT * FROM fsa_plans ORDER BY start_date").fetchall()


def fsa_status(conn, plan: str | None = None, today: date | None = None, fsa=FSA) -> dict | None:
    """Use-or-lose tracking for one plan year (default: the one containing today, else the latest)."""
    today = today or date.today()
    plans = fsa_plans(conn)
    if not plans:
        return None
    if plan:
        chosen = next((p for p in plans if p["name"].casefold() == plan.casefold()), None)
        if not chosen:
            raise ReportError(f"no FSA plan named {plan!r}")
    else:
        chosen = next((p for p in plans if p["start_date"] <= today.isoformat() <= p["end_date"]), plans[-1])
    used = sum(t["amount_cents"] for t in _rows(conn, chosen["start_date"], chosen["end_date"])
               if t["cat_name"] == fsa)
    end = date.fromisoformat(chosen["end_date"])
    start = date.fromisoformat(chosen["start_date"])
    days_left = max((end - today).days, 0)
    total_days = (end - start).days + 1
    elapsed = min(max((today - start).days + 1, 0), total_days)
    election = chosen["election_cents"]
    remaining = election - used
    return {"name": chosen["name"], "start": chosen["start_date"], "end": chosen["end_date"], "election": election,
            "used": used, "remaining": remaining, "pct_used": round(100 * used / election, 1),
            "pct_elapsed": round(100 * elapsed / total_days, 1), "days_left": days_left,
            "ended": today > end, "at_risk": remaining > 0 and days_left <= 60}


# ---------------------------------------------------------------- anomalies

@dataclass
class Anomaly:
    kind: str                # category-month | transaction | new-merchant
    when: str
    subject: str
    amount_cents: int
    expected_cents: int | None
    reason: str
    severity: str = "info"   # info | warn
    txn_ids: list = field(default_factory=list)


def _usd(c: int) -> str:
    return f"${abs(c) / 100:,.2f}"


def _month_add(ym: str, n: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    i = y * 12 + (m - 1) + n
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def category_month_outliers(conn, as_of: date, recent_months=3, min_history=4, k=3.0, floor_cents=5000):
    """A category's monthly spend vs its own trailing history (median + k robust deviations)."""
    series: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    ids: dict[tuple, list] = defaultdict(list)
    for t in _rows(conn, end=as_of.isoformat()):
        if t["cat_type"] != "spending":
            continue
        m = t["txn_date"][:7]
        series[t["cat_name"]][m] += -t["amount_cents"]
        ids[(t["cat_name"], m)].append(t["id"])
    cur = as_of.isoformat()[:7]
    out = []
    for cat, by_m in series.items():
        first = min(by_m)
        for m in (_month_add(cur, -i) for i in range(recent_months)):
            if m < first:
                continue
            hist, h = [], _month_add(m, -1)
            while h >= first and len(hist) < 12:
                hist.append(by_m.get(h, 0))
                h = _month_add(h, -1)
            v = by_m.get(m, 0)
            if len(hist) < min_history or v <= 0:
                continue
            med = statistics.median(hist)
            mad = statistics.median(abs(x - med) for x in hist) * 1.4826
            limit = med + max(k * mad, 0.5 * med)
            if v > limit and v - med >= floor_cents:
                state = " (month in progress)" if m == cur else ""
                out.append(Anomaly("category-month", m, cat, v, int(med),
                                   f"{cat}: {_usd(v)} in {m}{state} vs typical {_usd(int(med))} (limit {_usd(int(limit))})",
                                   "warn" if v - med > 2 * (limit - med) else "info", ids[(cat, m)]))
    return out


def transaction_outliers(conn, as_of: date, lookback_days=60, min_history=4, ratio=3.0, floor_cents=5000):
    """A charge far above what this merchant usually charges, and above anything it has charged before."""
    since = (as_of - timedelta(days=lookback_days)).isoformat()
    hist: dict[str, list[int]] = defaultdict(list)
    out = []
    for t in _rows(conn, end=as_of.isoformat()):
        if t["amount_cents"] >= 0 or t["cat_type"] not in ("spending", None):
            continue
        key, amt = t["merchant_key"], -t["amount_cents"]
        prior = hist[key]
        if t["txn_date"] >= since and len(prior) >= min_history:
            med = statistics.median(prior)
            mad = statistics.median(abs(x - med) for x in prior) * 1.4826
            # Unusual = well above typical AND a new high for this merchant. Merchants with two normal sizes
            # (a quick trip and a big shop) would otherwise flag every big shop.
            limit = max(ratio * med, med + 4 * mad, 1.25 * max(prior))
            if amt > limit and amt - med >= floor_cents:
                out.append(Anomaly("transaction", t["txn_date"], key, amt, int(med),
                                   f"{key}: {_usd(amt)} on {t['txn_date']} vs usual {_usd(int(med))}",
                                   "warn" if amt > 2 * limit else "info", [t["id"]]))
        prior.append(amt)
    return out


def new_merchants(conn, as_of: date, lookback_days=30, min_history_days=60, floor_cents=2500):
    """First-ever charges from a merchant (useful for spotting fraud). Needs real history first."""
    window = (as_of - timedelta(days=lookback_days)).isoformat()
    rows = [t for t in _rows(conn, end=as_of.isoformat())]
    if not rows:
        return []
    first_db = date.fromisoformat(rows[0]["txn_date"])
    if (date.fromisoformat(window) - first_db).days < min_history_days:
        return []
    seen: dict[str, list] = defaultdict(list)
    for t in rows:
        seen[t["merchant_key"]].append(t)
    out = []
    for key, ts in seen.items():
        if ts[0]["txn_date"] < window:
            continue
        spend = [t for t in ts if t["amount_cents"] < 0 and t["cat_type"] in ("spending", None)]
        if spend and -sum(t["amount_cents"] for t in spend) >= floor_cents:      # skip trivial first purchases
            total = -sum(t["amount_cents"] for t in spend)
            out.append(Anomaly("new-merchant", spend[0]["txn_date"], key, total, None,
                               f"First charge from {key} on {spend[0]['txn_date']}: {_usd(total)}", "info",
                               [t["id"] for t in spend]))
    return sorted(out, key=lambda a: -a.amount_cents)


def detect(conn, as_of: date | None = None) -> dict:
    as_of = as_of or date.today()
    first = conn.execute("SELECT MIN(txn_date) FROM transactions").fetchone()[0]
    notes = []
    if first is None:
        return {"anomalies": [], "notes": ["No transactions yet."]}
    span = (as_of - date.fromisoformat(first)).days
    if span < 150:
        notes.append(f"Only {span} days of history: month-level checks need about 5 months, so expect few results.")
    found = (category_month_outliers(conn, as_of) + transaction_outliers(conn, as_of) + new_merchants(conn, as_of))
    order = {"warn": 0, "info": 1}
    found.sort(key=lambda a: (order[a.severity], a.when), reverse=False)
    return {"anomalies": found, "notes": notes}


# ------------------------------------------------------------------ heatmap

def daily_spending(conn, start=None, end=None, account=None, levels=5, method="quantile") -> dict:
    """Spending per calendar day, shaded in `levels` steps (1 = lightest, `levels` = darkest; 0 = no spending).

    method 'quantile' (default) puts the same number of spending days in each shade, so one huge day (the
    mortgage) doesn't wash everything else out; 'linear' scales by the largest day. Transfers are excluded and
    unreviewed outflows are included, exactly as in `flow`."""
    if method not in ("quantile", "linear") or levels < 2:
        raise ReportError("method must be quantile or linear, with at least 2 levels")
    per_day: dict[str, int] = defaultdict(int)
    counts: dict[str, int] = defaultdict(int)
    for t in _rows(conn, start, end, account):
        kind, cents = _oriented(t)
        if kind == "spending" or (kind == "unreviewed" and t["amount_cents"] < 0):
            per_day[t["txn_date"]] += cents if kind == "spending" else -t["amount_cents"]
            counts[t["txn_date"]] += 1
    if not per_day:
        return {"days": [], "thresholds": [], "max": 0, "total": 0, "weekday_avg": [0] * 7, "method": method, "levels": levels}
    first, last = date.fromisoformat(start or min(per_day)), date.fromisoformat(end or max(per_day))
    vals = sorted(v for v in per_day.values() if v > 0)
    top = vals[-1] if vals else 0
    if method == "quantile" and vals:
        thr = [vals[min(len(vals) - 1, (k * len(vals)) // levels)] for k in range(1, levels)]
    else:
        thr = [top * k / levels for k in range(1, levels)]
    days, by_wd = [], [[0, 0] for _ in range(7)]
    d = first
    while d <= last:
        iso = d.isoformat()
        cents = max(per_day.get(iso, 0), 0)
        level = 0 if cents == 0 else 1 + sum(cents > x for x in thr)
        days.append({"date": iso, "cents": cents, "count": counts.get(iso, 0), "level": level})
        by_wd[d.weekday()][0] += cents
        by_wd[d.weekday()][1] += 1
        d += timedelta(days=1)
    return {"days": days, "thresholds": thr, "max": top, "total": sum(per_day.values()),
            "weekday_avg": [round(a / n) if n else 0 for a, n in by_wd], "method": method, "levels": levels}


# ---------------------------------------------------------------- transfers

def uncounted_transfers(conn, start=None, end=None) -> dict:
    """Transfer legs with no matching account loaded (e.g. payments to a card that was never imported).
    They are excluded from totals as transfers, so whatever they paid for is missing from spending."""
    res = pair_transfers(conn, start, end)
    out = [t for t in res["unmatched"] if t["amount_cents"] < 0]
    return {"count": len(out), "cents": -sum(t["amount_cents"] for t in out), "legs": out}


def pair_transfers(conn, start=None, end=None, window_days=4) -> dict:
    """Match each Transfer outflow to an equal inflow in a different account within a few days.
    Unmatched legs usually mean a missing import or an account you haven't loaded."""
    legs = [t for t in _rows(conn, start, end) if t["cat_type"] == "transfer"]
    outs = [t for t in legs if t["amount_cents"] < 0]
    ins = [t for t in legs if t["amount_cents"] > 0]
    used: set[int] = set()
    pairs = []
    cover = {r[0]: (r[1], r[2]) for r in conn.execute(
        "SELECT account_id, MIN(txn_date), MAX(txn_date) FROM transactions GROUP BY account_id")}
    for o in outs:
        best = None
        for i in ins:
            if i["id"] in used or i["account_id"] == o["account_id"] or i["amount_cents"] != -o["amount_cents"]:
                continue
            gap = abs((date.fromisoformat(i["txn_date"]) - date.fromisoformat(o["txn_date"])).days)
            if gap <= window_days and (best is None or (gap, i["id"]) < best[0]):
                best = ((gap, i["id"]), i)
        if best:
            used.add(best[1]["id"])
            used.add(o["id"])
            pairs.append((o, best[1]))
    def outside(t) -> bool:
        """Before/after every OTHER account's data: not a missing import, just a window that doesn't overlap."""
        d, others = date.fromisoformat(t["txn_date"]), [v for k, v in cover.items() if k != t["account_id"]]
        return bool(others) and all(d < date.fromisoformat(lo) - timedelta(days=window_days)
                                    or d > date.fromisoformat(hi) + timedelta(days=window_days) for lo, hi in others)
    rest = [t for t in legs if t["id"] not in used]
    return {"pairs": pairs, "unmatched": [t for t in rest if not outside(t)], "outside_range": [t for t in rest if outside(t)]}
