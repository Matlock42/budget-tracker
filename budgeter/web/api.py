"""JSON API behind the web interface.

Everything here is plain Python over SQLite, so it is tested without a server. The HTTP layer
(server.py) only does routing, security checks and serialisation.
"""
from __future__ import annotations

import re
import secrets
import threading
import time
from datetime import date, timedelta
from pathlib import Path

from .. import __version__, bankmap
from .. import categories as cats
from .. import engine
from .. import importer as imp
from .. import reports as rp
from .. import review as rv
from .. import rules as rl
from ..db import connect
from ..normalize import Normalizer
from ..profiles import detect, load_profile, load_profiles
from ..sniff import guess_profile
from ..transforms import ProfileError

MAX_UPLOAD = 25 * 1024 * 1024
PROFILE_NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{1,40}$")
GRANULARITIES = ("week", "month")
PRESETS = ("12m", "6m", "ytd", "all")


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status, self.message = status, message


def _one(q: dict, key: str, default=None):
    v = q.get(key)
    return (v[0] if isinstance(v, list) else v) if v not in (None, [], "") else default


def _int(q: dict, key: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(_one(q, key, default))))
    except (TypeError, ValueError):
        raise ApiError(400, f"{key} must be a whole number") from None


def _iso(v: str | None, name: str) -> str | None:
    if v is None:
        return None
    try:
        return date.fromisoformat(v).isoformat()
    except ValueError:
        raise ApiError(400, f"{name} must be a date like 2026-09-30") from None


def _month_add(ym: str, n: int) -> str:
    y, m = int(ym[:4]), int(ym[5:7])
    i = y * 12 + (m - 1) + n
    return f"{i // 12:04d}-{i % 12 + 1:02d}"


def _month_end(ym: str) -> str:
    nxt = date.fromisoformat(_month_add(ym, 1) + "-01")
    return (nxt - timedelta(days=1)).isoformat()


class App:
    def __init__(self, home, token: str | None = None):
        self.home = Path(home)
        self.config = self.home / "config"
        self.db_path = self.home / "data" / "budget.db"
        self.staging = self.home / "data" / "staging"
        self.token = token or secrets.token_urlsafe(24)
        self.lock = threading.RLock()
        self.undo_stack: list[dict] = []

    # ------------------------------------------------------------ setup
    def ensure_ready(self) -> bool:
        """Create the database on first run: categories, bank-category suggestions and starter rules."""
        fresh = not self.db_path.exists()
        conn = connect(self.db_path)
        try:
            n = cats.seed_if_empty(conn, self.config / "categories.toml")
            if n:
                bankmap.load_toml(conn, self.config / "bank_category_map.toml")
            if fresh and (self.config / "starter_rules.csv").exists():
                rl.import_csv(conn, self.config / "starter_rules.csv", default_source="starter")
        finally:
            conn.close()
        return fresh

    def conn(self):
        if not self.db_path.exists():
            raise ApiError(409, "No database yet. Start the server again to create one.")
        c = connect(self.db_path)
        c.execute("PRAGMA busy_timeout = 5000")
        return c

    # ------------------------------------------------------------ helpers
    def _window(self, conn) -> dict | None:
        """The default date window: the last 12 months ending at the latest month in which the most accounts have data
        (so a card export that runs a few days into the next month does not make a half-empty month the end)."""
        rows = conn.execute("SELECT account_id, substr(txn_date,1,7) m FROM transactions GROUP BY account_id, m").fetchall()
        if not rows:
            return None
        counts: dict[str, int] = {}
        for r in rows:
            counts[r["m"]] = counts.get(r["m"], 0) + 1          # how many accounts have data that month
        most = max(counts.values())
        last = max(m for m, n in counts.items() if n == most)    # latest month with the most accounts present
        first_all = conn.execute("SELECT MIN(txn_date), MAX(txn_date) FROM transactions").fetchone()
        start = max(_month_add(last, -11) + "-01", first_all[0])
        return {"start": start, "end": _month_end(last), "last_month": last,
                "first": first_all[0], "last": first_all[1]}

    def _range(self, conn, q: dict) -> tuple[str, str, str]:
        w = self._window(conn)
        if not w:
            raise ApiError(409, "No transactions yet. Import a file first.")
        preset = _one(q, "preset", "12m")
        if preset not in PRESETS:
            raise ApiError(400, f"preset must be one of {PRESETS}")
        start, end = w["start"], w["end"]
        if preset == "6m":
            start = max(_month_add(w["last_month"], -5) + "-01", w["first"])
        elif preset == "ytd":
            start = max(w["last_month"][:4] + "-01-01", w["first"])
        elif preset == "all":
            start, end = w["first"], w["last"]
        start, end = _iso(_one(q, "start"), "start") or start, _iso(_one(q, "end"), "end") or end
        if start > end:
            raise ApiError(400, "start is after end")
        return start, end, preset

    @staticmethod
    def _cat_names(conn) -> dict[int, str]:
        return {c["id"]: c["name"] for c in cats.list_categories(conn, include_archived=True)}

    # ------------------------------------------------------------ meta
    def meta(self, conn, q=None, body=None) -> dict:
        accounts = [dict(id=r["id"], name=r["name"], kind=r["kind"], rows=r["n"], first=r["lo"], last=r["hi"])
                    for r in conn.execute("""SELECT a.id, a.name, a.kind, COUNT(t.id) n, MIN(t.txn_date) lo, MAX(t.txn_date) hi
                                             FROM accounts a LEFT JOIN transactions t ON t.account_id = a.id GROUP BY a.id ORDER BY a.name""")]
        total = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
        pend = conn.execute("SELECT COUNT(*), COUNT(DISTINCT merchant_key) FROM transactions WHERE category_id IS NULL").fetchone()
        return {"version": __version__, "has_data": total > 0, "transactions": total,
                "pending_rows": pend[0], "pending_merchants": pend[1], "window": self._window(conn),
                "accounts": accounts,
                "categories": [dict(id=c["id"], name=c["name"], type=c["type"]) for c in cats.list_categories(conn)],
                "can_undo": bool(self.undo_stack)}

    # ------------------------------------------------------------ dashboard
    def dashboard(self, conn, q: dict, body=None) -> dict:
        start, end, preset = self._range(conn, q)
        gran = _one(q, "gran", "auto")
        if gran == "auto":
            gran = "month" if (date.fromisoformat(end) - date.fromisoformat(start)).days >= 75 else "week"
        if gran not in GRANULARITIES:
            raise ApiError(400, f"gran must be one of {GRANULARITIES}")
        ma_n = _int(q, "ma", 3 if gran == "month" else 4, 1, 12)
        heat = _one(q, "heat", "quantile")
        if heat not in ("quantile", "linear"):
            raise ApiError(400, "heat must be quantile or linear")
        flow = rp.flow(conn, gran, start, end)
        ma = [None if m is None else round(m) for m in rp.moving_average([r["net"] for r in flow], ma_n)]
        chosen = [c for c in q.get("cat", []) if c] if isinstance(q.get("cat"), list) else []
        periods, ser = rp.category_series(conn, gran, start, end, top=5, categories=chosen or None)
        avail = rp.category_series(conn, gran, start, end, top=60)[1]
        movers = None
        if len(flow) >= 2:
            cur, prev = flow[-1]["period"], flow[-2]["period"]
            movers = {"current": cur, "previous": prev, "rows": rp.movers(conn, gran, cur, prev)[:8]}
        summ = rp.summary(conn, start, end)
        unc = rp.uncounted_transfers(conn, start, end)
        pend = conn.execute("SELECT COUNT(*), COUNT(DISTINCT merchant_key) FROM transactions WHERE category_id IS NULL").fetchone()
        return {
            "range": {"start": start, "end": end, "preset": preset, "granularity": gran, "ma_window": ma_n},
            "flow": flow, "ma": ma,
            "series": {"periods": periods, "categories": ser,
                       "available": sorted(({"name": n, "total": sum(v)} for n, v in avail.items()), key=lambda r: -r["total"])},
            "movers": movers,
            "merchants": rp.top_merchants(conn, start, end, 10),
            "heatmap": rp.daily_spending(conn, start, end, method=heat),
            "summary": {k: v for k, v in summ.items()},
            "notices": {"pending_rows": pend[0], "pending_merchants": pend[1],
                        "range_unreviewed_rows": summ["unreviewed_count"],
                        "uncounted": {"count": unc["count"], "cents": unc["cents"],
                                      "names": sorted({" ".join(t["merchant_key"].split()[:2]) for t in unc["legs"]})}},
        }

    # ------------------------------------------------------------ overview
    def overview(self, conn, q: dict, body=None) -> dict:
        w = self._window(conn)
        if not w:
            raise ApiError(409, "No transactions yet. Import a file first.")
        month = _one(q, "month", w["last_month"])
        if not re.fullmatch(r"\d{4}-\d{2}", month):
            raise ApiError(400, "month must look like 2026-09")
        months = [_month_add(month, -2), _month_add(month, -1), month]
        s = rp.summary(conn, month + "-01", _month_end(month))
        table: dict[str, dict] = {}
        for line in rp.by_period(conn, months[0] + "-01", _month_end(month), "month"):
            if line.type == "spending":
                table.setdefault(line.category, {})[line.period] = line.cents
        unrev = {m: rp.summary(conn, m + "-01", _month_end(m))["unreviewed_out"] for m in months}
        avail = [r[0] for r in conn.execute("SELECT DISTINCT substr(txn_date,1,7) m FROM transactions ORDER BY m DESC")]
        return {"month": month, "months": months, "available_months": avail, "summary": s,
                "categories": sorted(({"name": n, "by_month": v} for n, v in table.items()),
                                     key=lambda r: -r["by_month"].get(month, 0)),
                "unreviewed_by_month": unrev,
                "medical": rp.medical_fsa(conn, w["start"], w["end"]), "window": w}

    # ------------------------------------------------------------ transactions
    def transactions(self, conn, q: dict, body=None) -> dict:
        where, params = ["1=1"], []
        text = _one(q, "q")
        if text:
            where.append("(t.description LIKE ? OR t.merchant_key LIKE ?)")
            params += [f"%{text}%"] * 2
        acct = _one(q, "account")
        if acct:
            where.append("a.name = ?")
            params.append(acct)
        cat = _one(q, "category")
        if cat == "__none__":
            where.append("t.category_id IS NULL")
        elif cat:
            where.append("c.name = ?")
            params.append(cat)
        status = _one(q, "status", "all")
        if status == "pending":
            where.append("t.category_id IS NULL")
        elif status == "suggested":
            where.append("t.category_id IS NULL AND t.suggested_category_id IS NOT NULL")
        elif status == "categorised":
            where.append("t.category_id IS NOT NULL")
        elif status != "all":
            raise ApiError(400, "status must be all, pending, suggested or categorised")
        for key, op in (("start", ">="), ("end", "<=")):
            v = _iso(_one(q, key), key)
            if v:
                where.append(f"t.txn_date {op} ?")
                params.append(v)
        base = ("FROM transactions t JOIN accounts a ON a.id = t.account_id LEFT JOIN categories c ON c.id = t.category_id"
                " LEFT JOIN categories sc ON sc.id = t.suggested_category_id WHERE " + " AND ".join(where))
        total = conn.execute("SELECT COUNT(*), COALESCE(SUM(t.amount_cents), 0) " + base, params).fetchone()
        limit, offset = _int(q, "limit", 100, 1, 500), _int(q, "offset", 0, 0, 10_000_000)
        rows = conn.execute("SELECT t.id, t.txn_date, a.name AS account, t.description, t.merchant_key, t.amount_cents, c.name AS category,"
                            " t.cat_method, sc.name AS suggestion, t.suggestion_note " + base +
                            " ORDER BY t.txn_date DESC, t.id DESC LIMIT ? OFFSET ?", (*params, limit, offset)).fetchall()
        return {"total": total[0], "sum_cents": total[1], "limit": limit, "offset": offset, "rows": [dict(r) for r in rows]}

    def set_category(self, conn, q, body: dict) -> dict:
        ids = body.get("ids")
        if not isinstance(ids, list) or not ids or not all(isinstance(i, int) for i in ids) or len(ids) > 500:
            raise ApiError(400, "ids must be a list of 1 to 500 transaction ids")
        category = body.get("category")
        snap = self._snapshot(conn, ids)
        try:
            if category in (None, ""):
                rv.send_back(conn, ids)
                result = {"updated": len(ids), "contradicted_rules": {}, "rule_id": None}
            else:
                result = rv.set_category(conn, ids, category, save_rule=bool(body.get("save_rule")), pattern=body.get("pattern") or None)
        except (rl.RuleError, cats.CategoryError) as e:
            raise ApiError(400, str(e)) from None
        self._push_undo(snap, label=f"Changed {len(ids)} transaction(s)", rule_id=result.get("rule_id"))
        return result

    # ------------------------------------------------------------ review
    def review(self, conn, q: dict, body=None) -> dict:
        groups = rv.pending_groups(conn)
        text = (_one(q, "q") or "").casefold()
        if text:
            groups = [g for g in groups if text in g.key.casefold()]
        limit, offset = _int(q, "limit", 200, 1, 1000), _int(q, "offset", 0, 0, 1_000_000)
        return {"total_groups": len(groups), "total_rows": sum(g.n for g in groups),
                "groups": [dict(key=g.key, n=g.n, total_cents=g.total_cents, first=g.first, last=g.last, sample=g.sample,
                                bank_categories=g.bank_categories, suggested=g.suggested_name, note=g.note, held=g.held)
                           for g in groups[offset:offset + limit]]}

    def review_group(self, conn, q: dict, body=None) -> dict:
        key = _one(q, "key")
        if not key:
            raise ApiError(400, "key is required")
        rows = conn.execute("SELECT t.id, t.txn_date, a.name AS account, t.description, t.amount_cents, t.bank_category, t.suggestion_note"
                            " FROM transactions t JOIN accounts a ON a.id = t.account_id"
                            " WHERE t.category_id IS NULL AND t.merchant_key = ? ORDER BY t.txn_date DESC, t.id DESC", (key,)).fetchall()
        if not rows:
            raise ApiError(404, "That merchant has nothing left to review.")
        out = {"key": key, "rows": [dict(r) for r in rows[:200]], "n": len(rows)}
        category = _one(q, "category")
        if category:
            try:
                cat = cats.get(conn, category)
                pattern = _one(q, "pattern") or rv.propose(conn, key, cat["id"])
                pv = rl.preview_rule(conn, rl.make_rule(conn, pattern, category))
                out["rule"] = {"pattern": pattern, "matches": len(pv.matches), "pending": pv.pending,
                               "settled": dict(pv.settled_by_category), "disagrees": len(pv.contradicts)}
            except (rl.RuleError, cats.CategoryError) as e:
                out["rule"] = {"error": str(e)}
        return out

    def review_resolve(self, conn, q, body: dict) -> dict:
        key, category = body.get("key"), body.get("category")
        if not key or not category:
            raise ApiError(400, "key and category are required")
        snap = self._snapshot(conn)
        try:
            r = rv.resolve_group(conn, key, category, save_rule=bool(body.get("save_rule")), pattern=body.get("pattern") or None)
        except (rl.RuleError, cats.CategoryError) as e:
            raise ApiError(400, str(e)) from None
        self._push_undo(snap, label=f"Categorised {r.rows_set} row(s) as {r.category}", rule_id=r.rule_id if r.rule_created else None)
        left = conn.execute("SELECT COUNT(*), COUNT(DISTINCT merchant_key) FROM transactions WHERE category_id IS NULL").fetchone()
        return {"rows_set": r.rows_set, "category": r.category, "rule_id": r.rule_id, "rule_created": r.rule_created,
                "pattern": r.pattern, "also_categorised": r.also_categorised, "pending_rows": left[0], "pending_merchants": left[1]}

    # ------------------------------------------------------------ undo
    STATE_COLS = "id, category_id, cat_method, rule_id, needs_review, suggested_category_id, suggestion_note"

    def _snapshot(self, conn, ids=None) -> list[tuple]:
        """State of every pending row (plus any named rows) so a decision, and everything it cascaded to, can be undone."""
        q = f"SELECT {self.STATE_COLS} FROM transactions WHERE category_id IS NULL"
        params: list = []
        if ids:
            q += f" OR id IN ({','.join('?' * len(ids))})"
            params = list(ids)
        return [tuple(r) for r in conn.execute(q, params)]

    def _push_undo(self, snap, label: str, rule_id=None):
        with self.lock:
            self.undo_stack.append({"snap": snap, "label": label, "rule_id": rule_id, "at": time.time()})
            del self.undo_stack[:-20]

    def undo(self, conn, q=None, body=None) -> dict:
        with self.lock:
            if not self.undo_stack:
                raise ApiError(409, "Nothing to undo.")
            step = self.undo_stack.pop()
        with conn:
            if step["rule_id"]:
                conn.execute("UPDATE transactions SET rule_id = NULL WHERE rule_id = ?", (step["rule_id"],))
                conn.execute("DELETE FROM rules WHERE id = ?", (step["rule_id"],))
            conn.executemany(
                "UPDATE transactions SET category_id=?, cat_method=?, rule_id=?, needs_review=?, suggested_category_id=?, suggestion_note=? WHERE id=?",
                [(r[1], r[2], r[3], r[4], r[5], r[6], r[0]) for r in step["snap"]])
        return {"undone": step["label"], "can_undo": bool(self.undo_stack)}

    # ------------------------------------------------------------ import
    def _cleanup_staging(self):
        if self.staging.exists():
            cutoff = time.time() - 86400
            for p in self.staging.glob("*.csv"):
                if p.stat().st_mtime < cutoff:
                    p.unlink(missing_ok=True)

    def _staged(self, iid: str) -> Path:
        if not re.fullmatch(r"[0-9a-f]{16}", iid or ""):
            raise ApiError(400, "bad import id")
        p = self.staging / f"{iid}.csv"
        if not p.exists():
            raise ApiError(404, "That upload has expired. Choose the file again.")
        return p

    def import_upload(self, conn, q: dict, body: bytes) -> dict:
        if not body:
            raise ApiError(400, "The file is empty.")
        if len(body) > MAX_UPLOAD:
            raise ApiError(413, "The file is larger than 25 MB.")
        self.staging.mkdir(parents=True, exist_ok=True)
        self._cleanup_staging()
        iid = secrets.token_hex(8)
        (self.staging / f"{iid}.csv").write_bytes(body)
        out = self._preview(conn, iid, _one(q, "filename", "upload.csv"), _one(q, "account"))
        out["id"] = iid
        return out

    def import_preview(self, conn, q: dict, body=None) -> dict:
        iid = _one(q, "id")
        out = self._preview(conn, iid, _one(q, "filename", "upload.csv"), _one(q, "account"))
        out["id"] = iid
        return out

    def _parse(self, conn, iid: str):
        path = self._staged(iid)
        profiles, _ = load_profiles(self.config / "profiles")
        try:
            headers, _, _ = imp.read_table(path)
        except imp.ImportProblem as e:
            raise ApiError(400, str(e)) from None
        det = detect(headers, profiles)
        return path, headers, det

    def _preview(self, conn, iid: str, filename: str, account: str | None) -> dict:
        path, headers, det = self._parse(conn, iid)
        if not det.profile:
            _, rows, _ = imp.read_table(path)
            return {"status": "no_profile", "filename": filename, "headers": headers,
                    "near_misses": [{"profile": p.name, "score": round(sc, 2)} for p, sc in det.near_misses],
                    "sample": [r for _, r in rows[:5]]}
        profile = det.profile
        headers, rows, sha = imp.read_table(path, profile.skip_rows, profile.delimiter)
        base = {"filename": filename, "profile": profile.name, "profile_version": profile.version, "headers": headers}
        missing = profile.missing_columns(headers)
        if missing:
            return {**base, "status": "blocked", "errors": [f"The profile expects columns this file doesn't have: {', '.join(missing)}"],
                    "warnings": [], "info": []}
        res = imp.parse_rows(profile, headers, rows, Normalizer.from_file(self.config / "normalize.toml"))
        report = imp.validate(res)
        problems = {"errors": report.errors, "warnings": report.warnings, "info": report.info,
                    "row_errors": [{"line": ln, "message": m} for ln, m in res.errors[:10]]}
        if report.errors:
            return {**base, "status": "blocked", **problems}
        try:
            plans = imp.plan_accounts(conn, profile, res.rows, account)
        except imp.ImportProblem as e:
            raise ApiError(400, str(e)) from None
        new, dup_db, dup_file = imp.preview_dedupe(conn, res.rows, plans)
        prev = imp.previous_import(conn, sha)
        dates = sorted(r.txn_date for r in res.rows)
        names = [r["name"] for r in conn.execute("SELECT name FROM accounts ORDER BY name")]
        return {
            **base, "status": "ok", **problems, "rows": len(res.rows), "first": dates[0], "last": dates[-1],
            "out_cents": sum(r.amount_cents for r in res.rows if r.amount_cents < 0),
            "in_cents": sum(r.amount_cents for r in res.rows if r.amount_cents > 0),
            "dedupe": {"new": new, "existing": dup_db, "repeated_in_file": dup_file},
            "already_imported": ({"at": prev["imported_at"], "rows": prev["rows_added"]} if prev else None),
            "accounts": [{"key": f"{k.kind}:{k.value}", "label": p.display(), "needs_name": p.needs_name,
                          "rows": sum(r.acct == k for r in res.rows), "existing_names": names if k.kind == "prompt" else []}
                         for k, p in plans.items()],
            "preview": [{"date": r.txn_date, "account": plans[r.acct].display(), "amount_cents": r.amount_cents,
                         "description": r.description[:60], "merchant_key": r.merchant_key[:40]} for r in res.rows[:10]],
        }

    def import_commit(self, conn, q, body: dict) -> dict:
        iid = body.get("id")
        path, headers, det = self._parse(conn, iid)
        if not det.profile:
            raise ApiError(400, "No profile matches this file yet.")
        profile = det.profile
        headers, rows, sha = imp.read_table(path, profile.skip_rows, profile.delimiter)
        res = imp.parse_rows(profile, headers, rows, Normalizer.from_file(self.config / "normalize.toml"))
        report = imp.validate(res)
        if report.errors:
            raise ApiError(400, "This file didn't pass validation: " + "; ".join(report.errors))
        plans = imp.plan_accounts(conn, profile, res.rows)
        names = body.get("names") or {}
        for ref, plan in plans.items():
            if plan.needs_name:
                name = (names.get(f"{ref.kind}:{ref.value}") or "").strip()
                if not name:
                    raise ApiError(400, f"Give the {plan.display()} a name first.")
                imp.assign_name(conn, plan, name)
        try:
            out = imp.commit(conn, profile, res, plans, str(body.get("filename") or "upload.csv")[:200], sha)
        except imp.ImportProblem as e:
            raise ApiError(400, str(e)) from None
        s = engine.run(conn)
        path.unlink(missing_ok=True)
        return {**out, "categorisation": {"targets": s.targets, "by_rules": sum(s.by_rule.values()), "fuzzy": s.fuzzy_auto,
                                          "suggested": s.suggested, "held": s.held, "unresolved": s.unresolved}}

    def import_draft(self, conn, q, body: dict) -> dict:
        name = body.get("name", "")
        if not PROFILE_NAME.match(name):
            raise ApiError(400, "Profile names use lowercase letters, numbers, - and _ (2 to 41 characters).")
        path = self._staged(body.get("id"))
        headers, rows, _ = imp.read_table(path)
        toml, notes = guess_profile(headers, rows, name, str(body.get("filename") or "your file"))
        return {"name": name, "toml": toml, "notes": notes}

    def import_save_profile(self, conn, q, body: dict) -> dict:
        name, text = body.get("name", ""), body.get("toml", "")
        if not PROFILE_NAME.match(name):
            raise ApiError(400, "Profile names use lowercase letters, numbers, - and _ (2 to 41 characters).")
        if len(text) > 20000:
            raise ApiError(400, "That profile is too long.")
        target = self.config / "profiles" / f"{name}.toml"
        if target.exists() and not body.get("overwrite"):
            raise ApiError(409, f"A profile named {name} already exists.")
        self.staging.mkdir(parents=True, exist_ok=True)
        tmp = self.staging / f"check-{secrets.token_hex(4)}.toml"
        tmp.write_text(text, encoding="utf-8")
        try:
            load_profile(tmp)
        except ProfileError as e:
            raise ApiError(400, str(e).replace(tmp.name, "profile")) from None
        finally:
            tmp.unlink(missing_ok=True)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        return {"saved": name}

    def imports(self, conn, q=None, body=None) -> dict:
        return {"imports": [dict(r) for r in conn.execute(
            "SELECT id, imported_at, file_name, profile, profile_version, rows_read, rows_added, rows_duplicate"
            " FROM import_log ORDER BY id DESC LIMIT 50")]}
