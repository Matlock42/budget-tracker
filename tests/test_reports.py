import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date

from budgeter import categories as cats
from budgeter import reports as rp
from budgeter.cli import main

from test_budgeter import Base
from test_rules import add_txn, cat_of


def months(n, start=(2026, 1)):
    y, m = start
    for i in range(n):
        yield f"{y + (m - 1 + i) // 12}-{(m - 1 + i) % 12 + 1:02d}"


class TestTotals(Base):
    def setUp(self):
        super().setUp()
        add_txn(self.conn, "KING SOOPERS", -10000, cat="Groceries", method="manual", date="2026-03-05")
        add_txn(self.conn, "KING SOOPERS", +2500, cat="Groceries", method="manual", date="2026-03-20")      # refund
        add_txn(self.conn, "EMPLOYER", +300000, cat="Salary", method="manual", date="2026-03-15")
        add_txn(self.conn, "SAVINGS XFER", -100000, cat="Transfer", method="manual", date="2026-03-10")
        add_txn(self.conn, "SAVINGS XFER", +100000, cat="Transfer", method="manual", acct=2, date="2026-03-10")
        add_txn(self.conn, "MYSTERY", -4000, date="2026-04-02")
        add_txn(self.conn, "FSA PAYOUT", +56000, cat="FSA Reimbursement", method="manual", date="2026-04-10")

    def test_by_period_orientation_and_exclusions(self):
        rows = {(l.period, l.category): (l.type, l.cents) for l in rp.by_period(self.conn)}
        self.assertEqual(rows[("2026-03", "Groceries")], ("spending", 7500))       # refund nets against spend
        self.assertEqual(rows[("2026-03", "Salary")], ("income", 300000))
        self.assertEqual(rows[("2026-04", "Unreviewed")], ("unreviewed", 4000))
        self.assertEqual(rows[("2026-04", "FSA Reimbursement")], ("income", 56000))       # income, own category
        self.assertFalse([k for k in rows if k[1] == "Transfer"])                  # transfers never counted

    def test_year_and_quarter_grouping(self):
        self.assertEqual({l.period for l in rp.by_period(self.conn, group="year")}, {"2026"})
        self.assertEqual({l.period for l in rp.by_period(self.conn, group="week")},
                         {"2026-03-02", "2026-03-09", "2026-03-16", "2026-03-30", "2026-04-06"})   # labelled by Monday
        self.assertEqual({l.period for l in rp.by_period(self.conn, group="quarter")}, {"2026-Q1", "2026-Q2"})
        with self.assertRaises(rp.ReportError):
            rp.by_period(self.conn, group="fortnight")

    def test_summary_keeps_unreviewed_separate_and_counts_cash_flow(self):
        s = rp.summary(self.conn)
        self.assertEqual((s["income"], s["spending"]), (300000 + 56000, 7500))
        self.assertEqual(s["income_by_category"], {"Salary": 300000, "FSA Reimbursement": 56000})   # separate from salary
        self.assertEqual((s["unreviewed_out"], s["unreviewed_count"], s["transfer_count"]), (4000, 1, 2))
        self.assertEqual(s["net"], 300000 + 56000 - 7500 - 4000)
        self.assertNotIn("reimbursed", s)

    def test_date_and_account_filters(self):
        self.assertEqual(rp.summary(self.conn, "2026-04-01", "2026-04-30")["income"], 56000)
        self.assertEqual(rp.summary(self.conn, account="Acct2")["count"], 1)


class TestDashboardData(Base):
    def setUp(self):
        super().setUp()
        # weeks (Monday labels): 2026-03-02, 03-09, (03-16 empty), 03-23
        add_txn(self.conn, "EMPLOYER", +200000, cat="Salary", method="manual", date="2026-03-03")
        add_txn(self.conn, "FSA", +50000, cat="FSA Reimbursement", method="manual", date="2026-03-04")
        add_txn(self.conn, "KING SOOPERS", -30000, cat="Groceries", method="manual", date="2026-03-05")
        add_txn(self.conn, "KING SOOPERS", -10000, cat="Groceries", method="manual", date="2026-03-12")
        add_txn(self.conn, "SHELL", -5000, cat="Gas/Auto", method="manual", date="2026-03-12")
        add_txn(self.conn, "MYSTERY", -2000, date="2026-03-24")
        add_txn(self.conn, "XFER", -99900, cat="Transfer", method="manual", date="2026-03-10")

    def test_flow_zero_fills_gaps_includes_unreviewed_and_excludes_transfers(self):
        rows = rp.flow(self.conn, "week")
        self.assertEqual([r["period"] for r in rows], ["2026-03-02", "2026-03-09", "2026-03-16", "2026-03-23"])
        self.assertEqual([(r["income"], r["expenses"], r["net"]) for r in rows],
                         [(250000, 30000, 220000), (0, 15000, -15000), (0, 0, 0), (0, 2000, -2000)])
        self.assertEqual(rows[3]["unreviewed"], 2000)
        self.assertEqual(sum(r["net"] for r in rows), rp.summary(self.conn)["net"])        # dashboard == ledger

    def test_savings_rate_is_undefined_not_zero_when_there_is_no_income(self):
        r = {x["period"]: x["savings_rate"] for x in rp.flow(self.conn, "week")}
        self.assertAlmostEqual(r["2026-03-02"], 100 * 220000 / 250000)         # 88%
        self.assertIsNone(r["2026-03-09"])                                      # no income that week
        self.assertIsNone(r["2026-03-16"])
        add_txn(self.conn, "EMPLOYER", +10000, cat="Salary", method="manual", date="2026-03-25")
        self.assertAlmostEqual({x["period"]: x["savings_rate"] for x in rp.flow(self.conn, "week")}["2026-03-23"], 100 * (10000 - 2000) / 10000)

    def test_flow_by_month_and_empty(self):
        self.assertEqual([r["period"] for r in rp.flow(self.conn, "month")], ["2026-03"])
        self.assertEqual(rp.flow(self.conn, "month", "2030-01-01"), [])

    def test_moving_average_never_reports_a_partial_window(self):
        self.assertEqual(rp.moving_average([1, 2, 3, 4], 2), [None, 1.5, 2.5, 3.5])
        self.assertEqual(rp.moving_average([1, 2], 3), [None, None])
        with self.assertRaises(rp.ReportError):
            rp.moving_average([1], 0)

    def test_category_series_top_n_and_chosen(self):
        periods, ser = rp.category_series(self.conn, "week", top=1)
        self.assertEqual((periods[0], periods[-1], list(ser)), ("2026-03-02", "2026-03-23", ["Groceries"]))
        self.assertEqual(ser["Groceries"], [30000, 10000, 0, 0])
        _, chosen = rp.category_series(self.conn, "week", categories=["Gas/Auto", "Nope"])
        self.assertEqual(list(chosen), ["Gas/Auto"])                                         # unknown names are ignored

    def test_movers_direction_new_and_flat(self):
        r = {m["category"]: m for m in rp.movers(self.conn, "week", "2026-03-09", "2026-03-02")}
        self.assertEqual((r["Groceries"]["direction"], r["Groceries"]["pct"], r["Groceries"]["change"]), ("down", -66.7, -20000))
        self.assertEqual((r["Gas/Auto"]["direction"], r["Gas/Auto"]["pct"]), ("new", None))
        self.assertEqual(rp.movers(self.conn, "week", "2026-03-09", "2026-03-02")[0]["category"], "Groceries")   # biggest first

    def test_top_merchants_counts_outflows_only(self):
        top = rp.top_merchants(self.conn)
        self.assertEqual([(m["merchant"], m["cents"], m["count"]) for m in top][:2], [("KING SOOPERS", 40000, 2), ("SHELL", 5000, 1)])
        self.assertNotIn("XFER", [m["merchant"] for m in top])


class TestMedicalAndFsa(Base):
    def test_gross_reimbursed_net(self):
        add_txn(self.conn, "CLINIC", -56000, cat="Medical/Wellbeing", method="manual", date="2026-02-01")
        add_txn(self.conn, "PHARMACY", -4000, cat="Medical/Wellbeing", method="manual", date="2026-02-03")
        add_txn(self.conn, "PHARMACY", +1000, cat="Medical/Wellbeing", method="manual", date="2026-02-04")   # refund
        add_txn(self.conn, "FSA", +56000, cat="FSA Reimbursement", method="manual", date="2026-02-20")
        self.assertEqual(rp.medical_fsa(self.conn), {"gross": 59000, "reimbursed": 56000, "net": 3000})
        s = rp.summary(self.conn)
        self.assertEqual(s["income"], 56000)                                     # FSA money counts as income...
        self.assertEqual(s["income_by_category"], {"FSA Reimbursement": 56000})  # ...in its own category

    def test_fsa_reimbursement_is_an_income_category(self):
        self.assertEqual(cats.get(self.conn, "FSA Reimbursement")["type"], "income")
        self.assertNotIn("reimbursement", cats.TYPES)

    def test_plan_status_use_or_lose(self):
        self.assertIsNone(rp.fsa_status(self.conn))
        rp.add_fsa_plan(self.conn, "2026", "2026-01-01", "2026-12-31", "2500")
        add_txn(self.conn, "FSA", +56000, cat="FSA Reimbursement", method="manual", date="2026-02-20")
        add_txn(self.conn, "FSA", +31600, cat="FSA Reimbursement", method="manual", date="2026-06-20")
        add_txn(self.conn, "FSA", +99999, cat="FSA Reimbursement", method="manual", date="2025-12-30")   # prior plan year
        st = rp.fsa_status(self.conn, today=date(2026, 11, 15))
        self.assertEqual((st["election"], st["used"], st["remaining"]), (250000, 87600, 162400))
        self.assertEqual((st["days_left"], st["at_risk"], st["pct_used"]), (46, True, 35.0))
        early = rp.fsa_status(self.conn, today=date(2026, 3, 1))
        self.assertFalse(early["at_risk"])
        done = rp.fsa_status(self.conn, today=date(2027, 2, 1))
        self.assertEqual((done["ended"], done["days_left"]), (True, 0))

    def test_plan_validation(self):
        for args in [("x", "2026-12-31", "2026-01-01", "100"), ("x", "nope", "2026-01-01", "100"), ("x", "2026-01-01", "2026-12-31", "0")]:
            with self.assertRaises(rp.ReportError):
                rp.add_fsa_plan(self.conn, *args)
        rp.add_fsa_plan(self.conn, "a", "2026-01-01", "2026-12-31", "100")
        with self.assertRaises(rp.ReportError):
            rp.add_fsa_plan(self.conn, "A", "2027-01-01", "2027-12-31", "100")      # duplicate name


class TestAnomalies(Base):
    def steady(self, key="KING SOOPERS", cat="Groceries", start=(2026, 1), n=6, base=-30000):
        for i, m in enumerate(months(n, start)):
            add_txn(self.conn, key, base - (i % 3) * 1500, cat=cat, method="manual", date=f"{m}-10")

    def test_flags_a_month_far_above_trailing_history(self):
        self.steady()                                                   # Jan..Jun ~ $300
        add_txn(self.conn, "KING SOOPERS", -90000, cat="Groceries", method="manual", date="2026-07-12")
        found = rp.category_month_outliers(self.conn, date(2026, 8, 5))
        self.assertEqual([(a.when, a.subject) for a in found], [("2026-07", "Groceries")])
        self.assertIn("typical", found[0].reason)
        self.assertTrue(found[0].txn_ids)

    def test_steady_spending_and_short_history_are_quiet(self):
        self.steady(n=7)
        self.assertEqual(rp.category_month_outliers(self.conn, date(2026, 8, 5)), [])
        self.steady(key="NEW GYM", cat="Entertainment", start=(2026, 6), n=2)
        add_txn(self.conn, "NEW GYM", -90000, cat="Entertainment", method="manual", date="2026-08-02")
        self.assertEqual([a for a in rp.category_month_outliers(self.conn, date(2026, 8, 30)) if a.subject == "Entertainment"], [])

    def test_in_progress_month_is_labelled(self):
        self.steady()
        add_txn(self.conn, "KING SOOPERS", -90000, cat="Groceries", method="manual", date="2026-07-02")
        found = rp.category_month_outliers(self.conn, date(2026, 7, 9))
        self.assertIn("in progress", found[0].reason)

    def test_transaction_outlier_vs_merchant_history(self):
        for m in months(6):
            add_txn(self.conn, "XCEL ENERGY", -12000, cat="Utilities", method="manual", date=f"{m}-15")
        add_txn(self.conn, "XCEL ENERGY", -61000, cat="Utilities", method="manual", date="2026-07-15")
        found = rp.transaction_outliers(self.conn, date(2026, 7, 20))
        self.assertEqual([(a.subject, a.amount_cents) for a in found], [("XCEL ENERGY", 61000)])
        self.assertEqual(rp.transaction_outliers(self.conn, date(2026, 12, 31)), [])         # outside lookback window

    def test_trivial_first_purchases_are_not_new_merchant_alerts(self):
        for m in months(6):
            add_txn(self.conn, "KING SOOPERS", -3000, cat="Groceries", method="manual", date=f"{m}-10")
        add_txn(self.conn, "PENNY CANDY", -254, date="2026-07-05")
        add_txn(self.conn, "NICE DINNER", -6400, date="2026-07-06")
        self.assertEqual([a.subject for a in rp.new_merchants(self.conn, date(2026, 7, 10))], ["NICE DINNER"])

    def test_new_merchant_needs_history_first(self):
        add_txn(self.conn, "FIRST EVER", -5000, date="2026-07-01")
        self.assertEqual(rp.new_merchants(self.conn, date(2026, 7, 10)), [])                   # no baseline yet
        for m in months(6):
            add_txn(self.conn, "KING SOOPERS", -3000, cat="Groceries", method="manual", date=f"{m}-10")
        add_txn(self.conn, "BRAND NEW SHOP", -7500, date="2026-07-05")
        found = rp.new_merchants(self.conn, date(2026, 7, 10))
        self.assertEqual([a.subject for a in found], ["BRAND NEW SHOP", "FIRST EVER"])      # biggest first
        self.assertEqual(rp.new_merchants(self.conn, date(2026, 9, 30)), [])                  # both now old news

    def test_detect_notes_short_history_and_empty_db(self):
        self.assertEqual(rp.detect(self.conn)["notes"], ["No transactions yet."])
        add_txn(self.conn, "X MARKET", -1000, date="2026-07-01")
        self.assertTrue(any("history" in n for n in rp.detect(self.conn, date(2026, 7, 10))["notes"]))


class TestTransferPairing(Base):
    def t(self, amount, acct, d, key="XFER"):
        return add_txn(self.conn, key, amount, cat="Transfer", method="manual", acct=acct, date=d)

    def test_pairs_across_accounts_within_window(self):
        a, b = self.t(-100000, 1, "2026-09-21"), self.t(+100000, 2, "2026-09-21")
        c, d = self.t(-123490, 1, "2026-09-21", "VISA"), self.t(+123490, 3, "2026-09-19", "CARD")
        res = rp.pair_transfers(self.conn)
        self.assertEqual(sorted((o["id"], i["id"]) for o, i in res["pairs"]), sorted([(a, b), (c, d)]))
        self.assertEqual(res["unmatched"], [])

    def test_orphans_wrong_amount_far_date_and_same_account(self):
        self.t(-25000, 1, "2026-09-18", "CARD PMT")                       # card side never imported
        self.t(-5000, 1, "2026-09-01")
        self.t(+5000, 2, "2026-09-20")                                    # too far apart
        self.t(-7000, 1, "2026-09-05")
        self.t(+7000, 1, "2026-09-05")                                    # same account: not a real pair
        res = rp.pair_transfers(self.conn)
        self.assertEqual(res["pairs"], [])
        self.assertEqual(len(res["unmatched"]) + len(res["outside_range"]), 5)
        self.assertEqual(len(res["unmatched"]), 2)                         # inside the other account's dates: worth a look

    def test_legs_outside_the_other_accounts_dates_are_not_alarms(self):
        # card payments from before the bank account's data begins: nothing is missing, the windows just don't overlap
        add_txn(self.conn, "BANK ROW", -1000, acct=1, date="2026-09-01")
        add_txn(self.conn, "BANK ROW", -1000, acct=1, date="2026-09-30")
        self.t(+500000, 2, "2025-03-17", "PAYMENT - THANK YOU")            # card side, a year earlier than acct 1 starts
        self.t(-123400, 1, "2026-09-10", "VISA WEB PAYMENT")               # inside acct 2's... no: after its data ends
        res = rp.pair_transfers(self.conn)
        self.assertEqual([t["merchant_key"] for t in res["outside_range"]].count("PAYMENT - THANK YOU"), 1)
        self.assertNotIn("PAYMENT - THANK YOU", [t["merchant_key"] for t in res["unmatched"]])

    def test_payments_to_a_card_that_was_never_imported_are_reported_as_uncounted(self):
        self.t(-25000, 1, "2026-09-18", "CAPITAL ONE WEB MOBILE PMT")
        self.t(-1000, 1, "2026-09-05")
        self.t(+1000, 2, "2026-09-05")                                      # a normal pair
        add_txn(self.conn, "X", -100, acct=2, date="2026-09-20")             # so acct 2's data spans the date
        u = rp.uncounted_transfers(self.conn)
        self.assertEqual((u["count"], u["cents"]), (1, 25000))

    def test_each_leg_is_used_once(self):
        self.t(-1000, 1, "2026-09-01")
        self.t(-1000, 1, "2026-09-02")
        self.t(+1000, 2, "2026-09-02")
        res = rp.pair_transfers(self.conn)
        self.assertEqual((len(res["pairs"]), len(res["unmatched"])), (1, 1))


class TestHeatmap(Base):
    def setUp(self):
        super().setUp()
        for d, amt in [("2026-03-02", -1000), ("2026-03-03", -2000), ("2026-03-03", -500), ("2026-03-05", -3000),
                       ("2026-03-06", -4000), ("2026-03-07", -175000)]:
            add_txn(self.conn, "SHOP", amt, cat="Groceries", method="manual", date=d)
        add_txn(self.conn, "XFER", -999900, cat="Transfer", method="manual", date="2026-03-04")     # never counts
        add_txn(self.conn, "MYSTERY", -1500, date="2026-03-08")                                      # unreviewed outflow counts
        add_txn(self.conn, "REFUND", +900, cat="Groceries", method="manual", date="2026-03-08")      # nets against that day

    def test_days_are_zero_filled_totalled_and_exclude_transfers(self):
        hm = rp.daily_spending(self.conn)
        d = {x["date"]: x for x in hm["days"]}
        self.assertEqual((hm["days"][0]["date"], hm["days"][-1]["date"], len(hm["days"])), ("2026-03-02", "2026-03-08", 7))
        self.assertEqual((d["2026-03-03"]["cents"], d["2026-03-03"]["count"]), (2500, 2))
        self.assertEqual((d["2026-03-04"]["cents"], d["2026-03-04"]["level"]), (0, 0))              # the transfer day is empty
        self.assertEqual(d["2026-03-08"]["cents"], 1500 - 900)                                      # unreviewed outflow, net of that day's refund
        self.assertEqual(hm["total"], 1000 + 2500 + 3000 + 4000 + 175000 + 1500 - 900)

    def test_quantile_shading_keeps_one_huge_day_from_washing_out_the_rest(self):
        q = {x["date"]: x["level"] for x in rp.daily_spending(self.conn)["days"]}
        self.assertEqual(q["2026-03-07"], 5)                                                         # the mortgage-sized day
        self.assertGreaterEqual(len({v for v in q.values() if v > 0}), 4)                            # others still spread across shades
        lin = {x["date"]: x["level"] for x in rp.daily_spending(self.conn, method="linear")["days"]}
        self.assertEqual({v for k, v in lin.items() if k != "2026-03-07" and v > 0}, {1})            # linear flattens everything else

    def test_weekday_averages_and_validation(self):
        hm = rp.daily_spending(self.conn)
        self.assertEqual(len(hm["weekday_avg"]), 7)
        self.assertEqual(hm["weekday_avg"][0], 1000)                                                 # Monday 2026-03-02
        for kw in ({"method": "median"}, {"levels": 1}):
            with self.assertRaises(rp.ReportError):
                rp.daily_spending(self.conn, **kw)
        self.assertEqual(rp.daily_spending(self.conn, "2030-01-01")["days"], [])


class TestOutlierRobustness(Base):
    def test_wide_swings_are_not_flagged_but_a_real_jump_is(self):
        for m, a in zip(months(8), (-2000, -9000, -2500, -11000, -3000, -10000, -2800, -9500)):          # grocery-like spread
            add_txn(self.conn, "KING SOOPERS", a, cat="Groceries", method="manual", date=f"{m}-10")
        add_txn(self.conn, "KING SOOPERS", -12000, cat="Groceries", method="manual", date="2026-09-10")
        self.assertEqual(rp.transaction_outliers(self.conn, date(2026, 9, 20)), [])                  # a big shop, but not a new high by a margin
        add_txn(self.conn, "KING SOOPERS", -90000, cat="Groceries", method="manual", date="2026-09-15")
        self.assertEqual([a.amount_cents for a in rp.transaction_outliers(self.conn, date(2026, 9, 20))], [90000])


class TestReportCli(Base):
    def test_commands_run_against_a_real_database_file(self):
        import shutil
        from pathlib import Path
        from test_budgeter import CONFIG
        home = self.dir / "home"
        shutil.copytree(CONFIG, home / "config")

        def run(*args):
            out = io.StringIO()
            with redirect_stdout(out), redirect_stderr(out):
                try:
                    code = main(["--home", str(home), *args])
                except SystemExit as e:
                    code = e.code
                    if isinstance(code, str):
                        out.write(code)
            return code, out.getvalue()

        self.assertEqual(run("init")[0], 0)
        (home / "in").mkdir()
        from test_budgeter import CHECKING
        (home / "in" / "c.csv").write_text(CHECKING)
        run("rules", "import", str(home / "config" / "starter_rules.csv"))
        self.assertEqual(run("import", str(home / "in" / "c.csv"), "--yes")[0], 0)
        code, out = run("report", "summary")
        self.assertEqual(code, 0, out)
        self.assertIn("Net cash flow", out)
        self.assertIn("NOT inside any category", out)
        self.assertEqual(run("report", "categories", "--by", "year")[0], 0)
        self.assertIn("Out of pocket after FSA", run("report", "medical")[1])
        self.assertIn("No FSA plan yet", run("report", "fsa")[1])
        self.assertEqual(run("fsa", "add", "2026", "--start", "2026-01-01", "--end", "2026-12-31", "--election", "2500")[0], 0)
        self.assertIn("$2,500.00", run("report", "fsa", "--as-of", "2026-10-08")[1])
        self.assertIn("Use-or-lose", run("report", "fsa", "--as-of", "2026-11-20")[1])
        self.assertEqual(run("fsa", "add", "bad", "--start", "x", "--end", "y", "--election", "1")[0].__class__, str)
        self.assertIn("matched pairs", run("report", "transfers")[1])
        self.assertEqual(run("report", "anomalies", "--as-of", "2026-10-08")[0], 0)


if __name__ == "__main__":
    unittest.main()
