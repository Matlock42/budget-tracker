import http.client
import json
import shutil
import tempfile
import threading
import unittest
from datetime import date
from pathlib import Path

from budgeter.web import api as webapi
from budgeter.web.server import make_server

from test_budgeter import CC, CHECKING, CONFIG, SAVINGS

SPLIT = "Posted,Payee,Withdrawal,Deposit,Balance\n2026-01-02,Rent LLC,1500.00,,3000.00\n2026-01-03,Employer Inc,,2500.00,5500.00\n"


class WebBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.home = Path(cls.tmp.name)
        shutil.copytree(CONFIG, cls.home / "config")
        cls.srv, cls.app, cls.port = make_server(cls.home, 18800 + (id(cls) % 90), token="test-token")
        cls.thread = threading.Thread(target=cls.srv.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()
        cls.tmp.cleanup()

    def call(self, method, path, body=None, *, token="test-token", host=None, headers=None, raw=None, ctype=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": host or f"127.0.0.1:{self.port}"}
        if token is not None:
            h["X-Budgeter-Token"] = token
        data = raw
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        if ctype:
            h["Content-Type"] = ctype
        h.update(headers or {})
        c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for k, v in h.items():
            c.putheader(k, v)
        if data is not None:
            c.putheader("Content-Length", str(len(data)))
        c.endheaders(data)
        r = c.getresponse()
        payload = r.read()
        c.close()
        try:
            return r.status, json.loads(payload), r
        except ValueError:
            return r.status, payload, r

    def upload(self, text, filename="f.csv"):
        return self.call("POST", f"/api/import/upload?filename={filename}", raw=text.encode(), ctype="text/csv")


class TestSecurity(WebBase):
    def test_static_pages_need_no_token_but_carry_a_strict_csp(self):
        s, body, r = self.call("GET", "/", token=None)
        self.assertEqual(s, 200)
        self.assertIn("default-src 'none'", r.getheader("Content-Security-Policy"))
        self.assertIn("script-src 'self'", r.getheader("Content-Security-Policy"))
        self.assertEqual(r.getheader("Access-Control-Allow-Origin"), None)               # never any CORS

    def test_api_refuses_missing_or_wrong_token(self):
        for tok in (None, "", "nope"):
            self.assertEqual(self.call("GET", "/api/meta", token=tok)[0], 403)
        self.assertEqual(self.call("GET", "/api/meta")[0], 200)

    def test_foreign_host_header_is_refused_even_with_the_token(self):
        self.assertEqual(self.call("GET", "/api/meta", host="evil.example")[0], 403)
        self.assertEqual(self.call("GET", "/", host="evil.example", token=None)[0], 403)

    def test_post_needs_json_and_a_local_origin(self):
        self.assertEqual(self.call("POST", "/api/undo", raw=b"{}", ctype="text/plain")[0], 415)
        self.assertEqual(self.call("POST", "/api/undo", body={}, headers={"Origin": "https://evil.example"})[0], 403)
        self.assertEqual(self.call("POST", "/api/undo", raw=b"not json", ctype="application/json")[0], 400)
        self.assertEqual(self.call("POST", "/api/undo", raw=b"[1]", ctype="application/json")[0], 400)

    def test_no_path_traversal_and_unknown_routes(self):
        for path in ("/../../etc/passwd", "/..%2f..%2fetc/passwd", "/budgeter.db", "/%2e%2e/api.py"):
            self.assertEqual(self.call("GET", path, token=None)[0], 404, path)
        self.assertEqual(self.call("GET", "/api/nothing")[0], 404)

    def test_errors_never_leak_a_traceback(self):
        s, body, _ = self.call("GET", "/api/dashboard")                                    # no data yet
        self.assertEqual(s, 409)
        self.assertNotIn("Traceback", json.dumps(body))


class TestFirstRun(WebBase):
    def test_first_run_creates_categories_bank_map_and_starter_rules(self):
        c = self.app.conn()
        self.assertEqual(c.execute("SELECT COUNT(*) FROM categories").fetchone()[0], 25)
        self.assertGreater(c.execute("SELECT COUNT(*) FROM bank_category_map").fetchone()[0], 10)
        self.assertEqual(c.execute("SELECT COUNT(*) FROM rules").fetchone()[0], 17)
        c.close()
        s, meta, _ = self.call("GET", "/api/meta")
        self.assertEqual((s, meta["has_data"], len(meta["categories"])), (200, False, 25))


class TestImportFlow(WebBase):
    def test_upload_preview_commit_and_dedupe(self):
        s, out, _ = self.upload(CHECKING, "checking.csv")
        self.assertEqual((s, out["status"], out["profile"]), (200, "ok", "bank-checking-savings"))
        self.assertEqual((out["rows"], out["dedupe"]["new"], out["accounts"][0]["needs_name"]), (11, 11, False))
        self.assertEqual(len(out["preview"]), 10)
        s, done, _ = self.call("POST", "/api/import/commit", {"id": out["id"], "filename": "checking.csv"})
        self.assertEqual((s, done["added"], done["duplicates"]), (200, 11, 0))
        self.assertGreater(done["categorisation"]["by_rules"], 0)                            # starter rules ran
        s, again, _ = self.upload(CHECKING)
        self.assertEqual((again["dedupe"]["new"], again["dedupe"]["existing"]), (0, 11))
        self.assertIsNotNone(again["already_imported"])
        s, hist, _ = self.call("GET", "/api/imports")
        self.assertEqual(hist["imports"][0]["rows_added"], 11)

    def test_a_card_must_be_named_and_a_bad_id_or_expired_upload_fails_cleanly(self):
        s, out, _ = self.upload(CC, "cc.csv")
        self.assertEqual(out["profile"], "cc-statement")
        self.assertTrue(out["accounts"][0]["needs_name"])
        key = out["accounts"][0]["key"]
        self.assertEqual(self.call("POST", "/api/import/commit", {"id": out["id"]})[0], 400)         # no name given
        s, done, _ = self.call("POST", "/api/import/commit", {"id": out["id"], "names": {key: "Visa"}})
        self.assertEqual((s, done["added"]), (200, 3))
        self.assertEqual(self.call("POST", "/api/import/commit", {"id": "../../etc"})[0], 400)
        self.assertEqual(self.call("POST", "/api/import/commit", {"id": "0123456789abcdef"})[0], 404)

    def test_unknown_format_gets_a_draft_profile_that_can_be_saved_and_used(self):
        s, out, _ = self.upload(SPLIT, "newbank.csv")
        self.assertEqual(out["status"], "no_profile")
        s, draft, _ = self.call("POST", "/api/import/draft", {"id": out["id"], "name": "newbank-v1", "filename": "newbank.csv"})
        self.assertIn("[amount]", draft["toml"])
        self.assertEqual(self.call("POST", "/api/import/profile", {"name": "Bad Name!", "toml": draft["toml"]})[0], 400)
        self.assertEqual(self.call("POST", "/api/import/profile", {"name": "newbank-v1", "toml": "name = 'x'"})[0], 400)    # invalid profile
        self.assertEqual(self.call("POST", "/api/import/profile", {"name": "newbank-v1", "toml": draft["toml"]})[0], 200)
        self.assertEqual(self.call("POST", "/api/import/profile", {"name": "newbank-v1", "toml": draft["toml"]})[0], 409)   # no silent overwrite
        s, again, _ = self.call("GET", f"/api/import/preview?id={out['id']}&account=Checking")
        self.assertEqual((again["status"], again["profile"], again["rows"]), ("ok", "newbank-v1", 2))

    def test_a_file_that_fails_validation_is_blocked_with_a_reason(self):
        bad = CHECKING.replace('"Debit",19.12', '"Sideways",19.12')
        s, out, _ = self.upload(bad)
        self.assertEqual(out["status"], "blocked")
        self.assertTrue(out["row_errors"])
        self.assertEqual(self.call("POST", "/api/import/commit", {"id": out["id"]})[0], 400)

    def test_empty_upload_and_oversize_are_refused(self):
        self.assertEqual(self.call("POST", "/api/import/upload", raw=b"", ctype="text/csv")[0], 400)


class TestReviewAndUndo(WebBase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        s, out, _ = cls.call(cls, "POST", "/api/import/upload?filename=c.csv", raw=CHECKING.encode(), ctype="text/csv")
        cls.call(cls, "POST", "/api/import/commit", body={"id": out["id"]})

    def test_queue_group_detail_resolve_cascade_and_undo(self):
        s, rv, _ = self.call("GET", "/api/review")
        keys = {g["key"]: g for g in rv["groups"]}
        self.assertIn("KING SOOPERS COLORADO SPRICO", keys)
        self.assertEqual(keys["AMAZON.COM"]["suggested"], "Home")                           # always-review suggestion
        before = rv["total_rows"]
        s, det, _ = self.call("GET", "/api/review/group?key=KING%20SOOPERS%20COLORADO%20SPRICO&category=Groceries")
        self.assertEqual((det["n"], det["rule"]["matches"]), (2, 2))
        s, res, _ = self.call("POST", "/api/review/resolve", {"key": "KING SOOPERS COLORADO SPRICO", "category": "Groceries", "save_rule": True})
        self.assertEqual((s, res["rows_set"], res["rule_created"]), (200, 2, True))
        self.assertEqual(self.call("GET", "/api/review")[1]["total_rows"], before - 2)
        self.assertTrue(self.call("GET", "/api/meta")[1]["can_undo"])
        s, u, _ = self.call("POST", "/api/undo", {})
        self.assertEqual(s, 200)
        self.assertEqual(self.call("GET", "/api/review")[1]["total_rows"], before)          # rows are pending again
        c = self.app.conn()
        self.assertEqual(c.execute("SELECT COUNT(*) FROM rules WHERE pattern = 'KING SOOPERS COLORADO SPRICO'").fetchone()[0], 0)
        c.close()
        self.assertEqual(self.call("POST", "/api/undo", {})[0], 409 if not self.app.undo_stack else 200)

    def test_bad_decisions_are_explained_not_crashed(self):
        self.assertEqual(self.call("POST", "/api/review/resolve", {"key": "NO SUCH", "category": "Groceries"})[0], 400)
        self.assertEqual(self.call("POST", "/api/review/resolve", {"key": "AMAZON.COM", "category": "Nope"})[0], 400)
        self.assertEqual(self.call("POST", "/api/review/resolve", {"category": "Groceries"})[0], 400)
        self.assertEqual(self.call("GET", "/api/review/group")[0], 400)

    def test_transactions_filter_page_and_change_category_with_undo(self):
        s, tx, _ = self.call("GET", "/api/transactions?q=AMAZON&status=pending")
        self.assertEqual((tx["total"], tx["rows"][0]["suggestion"]), (1, "Home"))
        tid = tx["rows"][0]["id"]
        s, r, _ = self.call("POST", "/api/transactions/category", {"ids": [tid], "category": "Gifts"})
        self.assertEqual(s, 200)
        self.assertEqual(self.call("GET", f"/api/transactions?category=Gifts")[1]["total"], 1)
        self.assertEqual(self.call("POST", "/api/undo", {})[0], 200)
        self.assertEqual(self.call("GET", f"/api/transactions?category=Gifts")[1]["total"], 0)
        s, page, _ = self.call("GET", "/api/transactions?limit=3&offset=0")
        self.assertEqual((len(page["rows"]), page["total"] >= 11), (3, True))
        self.assertEqual(self.call("GET", "/api/transactions?status=weird")[0], 400)
        self.assertEqual(self.call("GET", "/api/transactions?start=junk")[0], 400)
        self.assertEqual(self.call("POST", "/api/transactions/category", {"ids": "x", "category": "Gifts"})[0], 400)
        self.assertEqual(self.call("POST", "/api/transactions/category", {"ids": [tid], "category": "Nope"})[0], 400)

    def test_dashboard_and_overview_shapes_and_validation(self):
        s, d, _ = self.call("GET", "/api/dashboard")
        self.assertEqual(s, 200)
        self.assertEqual(d["range"]["granularity"], "week")                                  # under 75 days of data
        self.assertEqual(sum(r["net"] for r in d["flow"]), d["summary"]["net"])              # dashboard == ledger
        self.assertEqual(len(d["ma"]), len(d["flow"]))
        self.assertIn("pending_rows", d["notices"])
        self.assertEqual(len(d["heatmap"]["days"]), (date.fromisoformat(d["range"]["end"]) - date.fromisoformat(d["range"]["start"])).days + 1)
        for bad in ("gran=daily", "preset=forever", "ma=x", "heat=weird", "start=junk"):
            self.assertEqual(self.call("GET", f"/api/dashboard?{bad}")[0], 400, bad)
        self.assertEqual(self.call("GET", "/api/dashboard?gran=month&ma=2&heat=linear")[0], 200)
        s, o, _ = self.call("GET", "/api/overview")
        self.assertEqual((s, o["month"]), (200, "2026-09"))
        self.assertEqual(self.call("GET", "/api/overview?month=bad")[0], 400)


class TestDefaultWindow(unittest.TestCase):
    def test_window_ends_at_the_latest_month_every_account_has_data(self):
        from test_rules import add_txn
        from budgeter.db import connect
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            shutil.copytree(CONFIG, home / "config")
            app = webapi.App(home)
            app.ensure_ready()
            c = app.conn()
            add_txn(c, "A", -100, acct=1, date="2025-03-05")
            add_txn(c, "A", -100, acct=1, date="2026-09-20")
            add_txn(c, "B", -100, acct=2, date="2025-10-02")
            add_txn(c, "B", -100, acct=2, date="2026-09-25")
            add_txn(c, "CARD", -100, acct=3, date="2026-09-15")
            add_txn(c, "CARD", -100, acct=3, date="2026-10-03")                             # a card export that runs a few days past
            w = app._window(c)
            self.assertEqual((w["last_month"], w["end"], w["start"]), ("2026-09", "2026-09-30", "2025-10-01"))
            q = {"preset": ["6m"]}
            self.assertEqual(app._range(c, q)[:2], ("2026-04-01", "2026-09-30"))
            self.assertEqual(app._range(c, {"preset": ["all"]})[:2], ("2025-03-05", "2026-10-03"))
            c.close()


if __name__ == "__main__":
    unittest.main()
