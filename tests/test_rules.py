import contextlib
import io
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from budgeter import bootstrap as boot
from budgeter import categories as cats
from budgeter import engine, fuzzy
from budgeter import importer as imp
from budgeter import review as rv
from budgeter import rules as rl
from budgeter.cli import main
from budgeter.db import SCHEMA_V1, connect

from test_budgeter import CC, CHECKING, CONFIG, LEGACY, SAVINGS, Base

LEGACY_FULL = '''Date,Cleaned_Description,Amount,Balance,Category
01/21/2025,CAPITAL ONE,-$191.14,"$4,248.85",CC Payment
01/17/2025,KING SOOPERS # 1070 BAPTIST RD,-$80.96,"$4,439.99",Groceries
01/17/2025,KING SOOPERS # 1070 BAPTIST RD,-$4.00,"$4,520.95",Groceries
01/16/2025,BARNESNOBLE,-$38.40,"$4,524.95",Entertainment
01/15/2025,INCLEARING CHECK (#995321),-$132.54,"$4,563.35",Utilities
01/15/2025,CHEYENNE MT ZOO,-$5.40,"$4,695.89",Entertainment
01/15/2025,DFAS-CLEVELAND FED SALARY,"$2,835.08","$4,701.29",Income
01/14/2025,SEI 13079 1011 S. 21st St,-$47.93,"$1,866.21",Gas
01/14/2025,CHPG TRILAKES NHC,-$10.00,"$1,914.14",Medical
01/14/2025,APPLE COM BILL CUPERTINOCA,-$0.99,"$1,924.14",Subscription
01/13/2025,KING SOOPERS,-$63.48,"$1,925.13",Groceries
01/09/2025,INCLEARING CHECK (#2077),-$280.00,"$1,988.61",Daycare
01/09/2025,COLORADO SPRINGS WEB,-$71.97,"$2,268.61",Utilities
01/09/2025,CO DRIVER SRVS,-$32.33,"$2,340.58",Auto
01/09/2025,PAPA MURPHY S,-$24.74,"$2,372.91",Dining Out
01/07/2025,FCB Online Transfer CC Payment,"-$2,000.00","$2,397.65",CC Payment
01/06/2025,TRANSAMERICA INS PREM PPD,-$282.05,"$4,397.65",Insurance
01/06/2025,LIBERTY NATIONAL INS. PREM PPD,-$121.71,"$4,679.70",Insurance
01/03/2025,PERSHING BROKERAGE PPD ,-$50.00,"$4,801.41",Retirement
01/03/2025,FSA REIMBURSEMENT EDI PYMNTS,$560.00,"$4,851.41",FSA Reimbursment
01/02/2025,SP LEAPSREBOUNDS,-$286.45,"$4,291.41",Entertainment
01/02/2025,CO MOTOR VEHICLE SERVI,-$70.59,"$4,577.86",Auto
01/02/2025,KING SOOPERS #5077 1070 W BAPTIST RD,-$51.11,"$4,648.45",Groceries
01/02/2025,KING SOOPERS 1014 VINE ST,-$37.84,"$4,699.56",Groceries
12/31/2024,INTEREST DEPOSIT,$0.01,"$4,737.40",Income
12/31/2024,MPIX 610 E JEFFERSON,-$77.27,"$4,737.39",Gifts
12/31/2024,13079 Colorado SpriCO,-$47.05,"$4,814.66",Utilities
12/31/2024,DFAS-CLEVELAND FED SALARY PPD,"$2,830.90","$4,861.71",Income
12/30/2024,CHASE MTGE WEB  DESC: ONLINE PMT,"-$1,750.00","$2,030.81",Mortgage
12/30/2024,INCLEARING CHECK (#995320),-$75.86,"$3,780.81",Utilities
12/27/2024,FSAREIMBURSEMENT EDI PYMNTS PPD,$316.00,"$3,856.67",FSA Reimbursement
12/24/2024,MOUNTAIN VIEW EL WEB  DESC: ONLINE PMT,-$88.00,"$3,540.67",Utilities
'''


def add_txn(conn, key, amount_cents=-1000, *, cat=None, method=None, rule_id=None, desc=None, acct=1,
            date="2026-09-01", mcc=None, suggested=None):
    """Insert a transaction directly (bypassing the importer) for engine tests."""
    if not conn.execute("SELECT 1 FROM accounts WHERE id = ?", (acct,)).fetchone():
        conn.execute("INSERT INTO accounts(id, name) VALUES (?, ?)", (acct, f"Acct{acct}"))
    if not conn.execute("SELECT 1 FROM import_log WHERE id = 1").fetchone():
        conn.execute("INSERT INTO import_log(id, file_name, file_sha256, profile, profile_version, rows_read,"
                     " rows_added, rows_duplicate) VALUES (1, 'x', 'x', 'test', 1, 0, 0, 0)")
    n = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    cat_id = cats.get(conn, cat)["id"] if cat else None
    cur = conn.execute(
        "INSERT INTO transactions(account_id, import_id, txn_date, description, merchant_key, amount_cents, mcc,"
        " profile, dedupe_key, category_id, cat_method, rule_id, needs_review, suggested_category_id)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (acct, 1, date, desc or key, key, amount_cents, mcc, "test", f"k{n}", cat_id, method, rule_id,
         0 if cat_id else 1, suggested))
    conn.commit()
    return cur.lastrowid


def cat_of(conn, txn_id):
    r = conn.execute("SELECT c.name FROM transactions t LEFT JOIN categories c ON c.id = t.category_id "
                     "WHERE t.id = ?", (txn_id,)).fetchone()
    return r[0]


class RuleBase(Base):
    def add(self, pattern, category, **kw):
        rid, _ = rl.add_rule(self.conn, rl.make_rule(self.conn, pattern, category, **kw))
        return rid


class TestRuleMatching(RuleBase):
    def row(self, key="KING SOOPERS COLORADO SPRICO", amount=-1912, mcc=None, acct=1, desc=None):
        return {"merchant_key": key, "description": desc or key, "amount_cents": amount, "mcc": mcc, "account_id": acct}

    def mk(self, pattern, **kw):
        return rl.make_rule(self.conn, pattern, "Groceries", **kw)

    def test_contains_is_case_and_whitespace_insensitive(self):
        self.assertTrue(self.mk("king  soopers").matches(self.row()))
        self.assertFalse(self.mk("whole foods").matches(self.row()))

    def test_regex_and_description_field(self):
        self.assertTrue(self.mk(r"^KING\b.*SPRICO$", match_type="regex").matches(self.row()))
        r = self.mk("CARD# 1234", match_field="description")
        self.assertTrue(r.matches(self.row(desc="KING SOOPERS CARD# 1234 POS")))
        self.assertFalse(r.matches(self.row()))

    def test_amount_range_uses_absolute_value(self):
        r = self.mk("KING SOOPERS", min="10", max="20")
        self.assertTrue(r.matches(self.row(amount=-1912)))
        self.assertTrue(r.matches(self.row(amount=+1912)))        # refunds follow the same rule
        self.assertFalse(r.matches(self.row(amount=-2001)))
        self.assertFalse(r.matches(self.row(amount=-999)))

    def test_mcc_and_account_conditions(self):
        r = self.mk("KING SOOPERS", mcc="5411")
        self.assertTrue(r.matches(self.row(mcc="5411")))
        self.assertFalse(r.matches(self.row(mcc="5812")))
        self.conn.execute("INSERT INTO accounts(id, name) VALUES (7, 'Visa')")
        r = self.mk("KING SOOPERS", account="Visa")
        self.assertTrue(r.matches(self.row(acct=7)))
        self.assertFalse(r.matches(self.row(acct=1)))

    def test_bad_rules_are_rejected(self):
        for kw, pat in [({}, "AB"), ({"match_type": "regex"}, "(unclosed"), ({"min": "20", "max": "10"}, "KING SOOPERS")]:
            with self.assertRaises(rl.RuleError):
                self.mk(pat, **kw)
        with self.assertRaises(rl.RuleError):
            self.mk("KING SOOPERS", account="Nope")

    def test_archived_category_rejected(self):
        cats.set_archived(self.conn, "Gifts", True)
        with self.assertRaises(rl.RuleError):
            rl.make_rule(self.conn, "WHATEVER", "Gifts")

    def test_ordering_specific_beats_general(self):
        general = self.add("AMAZON", "Home")
        longer = self.add("AMAZON PRIME", "Subscriptions")
        ranged = self.add("AMAZON", "Entertainment", min="14", max="15")
        rules = rl.load_rules(self.conn)
        t = self.row("AMAZON PRIME VIDEO", -1499)
        self.assertEqual(rl.first_match(rules, t).id, ranged)              # constraints beat length
        self.assertEqual(rl.first_match(rules, self.row("AMAZON PRIME VIDEO", -500)).id, longer)
        self.assertEqual(rl.first_match(rules, self.row("AMAZON.COM", -500)).id, general)
        hi = self.add("PRIME VIDEO", "Gifts", priority=1)                  # explicit priority beats everything
        self.assertEqual(rl.first_match(rl.load_rules(self.conn), t).id, hi)

    def test_merchant_beats_location_tail_even_when_the_tail_pattern_is_longer(self):
        king = self.add("KING SOOPERS", "Groceries")
        self.add("COLORADO SPRICO", "Utilities")            # 15 chars vs 12, but it matches later in the text
        rules = rl.load_rules(self.conn)
        self.assertEqual(rl.first_match(rules, self.row("KING SOOPERS COLORADO SPRICO")).id, king)
        self.assertEqual(rl.first_match(rules, self.row("COLORADO SPRICO")).category_id,
                         cats.get(self.conn, "Utilities")["id"])

    def test_duplicate_rule_is_not_added_twice_but_conflicting_one_errors(self):
        a = self.add("KING SOOPERS", "Groceries")
        _, created = rl.add_rule(self.conn, rl.make_rule(self.conn, "king  soopers", "Groceries"))
        self.assertFalse(created)
        with self.assertRaises(rl.RuleError):
            rl.add_rule(self.conn, rl.make_rule(self.conn, "KING SOOPERS", "Dining Out"))
        self.assertEqual(len(rl.load_rules(self.conn)), 1)


class TestEngine(RuleBase):
    def load_starter(self):
        return rl.import_csv(self.conn, CONFIG / "starter_rules.csv")

    def test_starter_rules_categorise_transfers_income_fees_on_real_samples(self):
        self.run_import("checking.csv", CHECKING)
        self.run_import("savings.csv", SAVINGS)
        self.run_import("cc.csv", CC, account="Visa")
        self.load_starter()
        s = engine.run(self.conn)
        q = lambda frag: self.conn.execute(
            "SELECT c.name FROM transactions t LEFT JOIN categories c ON c.id=t.category_id "
            "WHERE t.merchant_key LIKE ?", (f"%{frag}%",)).fetchall()
        self.assertEqual({r[0] for r in q("INTEREST DEPOSIT")}, {"Interest"})
        self.assertEqual({r[0] for r in q("FED SALARY")}, {"Salary"})
        self.assertEqual({r[0] for r in q("SWEEP TRANSFER")}, {"Transfer"})
        self.assertEqual({r[0] for r in q("TRANSFER FROM SAVINGS")}, {"Transfer"})
        self.assertEqual({r[0] for r in q("VISA WEB PAYMENT")}, {"Transfer"})
        self.assertEqual({r[0] for r in q("CAPITAL ONE WEB MOBILE PMT")}, {"Transfer"})
        self.assertEqual({r[0] for r in q("INTERNET PMT")}, {"Transfer"})
        self.assertEqual({r[0] for r in q("EXCESS MMKT")}, {"Fees"})
        # King Soopers has no rule yet -> unreviewed; Amazon is always-review -> suggestion only
        self.assertEqual({r[0] for r in q("KING SOOPERS")}, {None})
        amz = self.conn.execute("SELECT * FROM transactions WHERE merchant_key = 'AMAZON.COM'").fetchone()
        self.assertIsNone(amz["category_id"])
        self.assertEqual(amz["suggested_category_id"], cats.get(self.conn, "Home")["id"])
        self.assertGreater(s.suggested, 0)

    def test_dry_run_writes_nothing_and_apply_is_idempotent(self):
        self.run_import("checking.csv", CHECKING)
        self.load_starter()
        s = engine.run(self.conn, dry_run=True)
        self.assertGreater(s.categorised, 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions WHERE category_id IS NOT NULL").fetchone()[0], 0)
        engine.run(self.conn)
        again = engine.run(self.conn)
        self.assertEqual(again.categorised, 0)                                   # nothing newly decided

    def test_manual_decisions_survive_reapply(self):
        t = add_txn(self.conn, "KING SOOPERS", -500)
        rid = self.add("KING SOOPERS", "Groceries")
        engine.run(self.conn)
        self.assertEqual(cat_of(self.conn, t), "Groceries")
        rv.set_category(self.conn, [t], "Gifts")
        engine.run(self.conn, reapply=True)
        self.assertEqual(cat_of(self.conn, t), "Gifts")
        row = self.conn.execute("SELECT cat_method, rule_id FROM transactions WHERE id=?", (t,)).fetchone()
        self.assertEqual((row[0], row[1]), ("manual", None))

    def test_reapply_picks_up_rule_edits_for_rule_rows_only(self):
        a = add_txn(self.conn, "SHELL OIL")
        rid = self.add("SHELL OIL", "Gas/Auto")
        engine.run(self.conn)
        rl.delete_rule(self.conn, rid)
        self.add("SHELL OIL", "Dining Out")
        engine.run(self.conn)                                  # plain apply leaves settled rows alone
        self.assertEqual(cat_of(self.conn, a), "Gas/Auto")
        engine.run(self.conn, reapply=True)
        self.assertEqual(cat_of(self.conn, a), "Dining Out")

    def test_disabled_rule_does_not_fire(self):
        t = add_txn(self.conn, "SHELL OIL")
        rid = self.add("SHELL OIL", "Gas/Auto")
        rl.set_enabled(self.conn, rid, False)
        engine.run(self.conn)
        self.assertIsNone(cat_of(self.conn, t))

    def test_amount_ranges_split_a_single_merchant(self):
        small = add_txn(self.conn, "AMAZON.COM", -1499)
        big = add_txn(self.conn, "AMAZON.COM", -8999)
        self.add("AMAZON.COM", "Subscriptions", min="14", max="15")
        self.add("AMAZON.COM", "Home", always_review=True)
        engine.run(self.conn)
        self.assertEqual(cat_of(self.conn, small), "Subscriptions")
        self.assertIsNone(cat_of(self.conn, big))              # falls through to the always-review rule


class TestFuzzy(RuleBase):
    def seed_rule_history(self, key, category, n=2):
        rid = self.add(key, category)
        for _ in range(n):
            add_txn(self.conn, key, cat=category, method="rule", rule_id=rid)
        return rid

    def test_near_identical_auto_applies(self):
        self.seed_rule_history("WHOLE FOODS MARKET", "Groceries")
        t = add_txn(self.conn, "WHOLE FODS MARKET")             # typo: 97% similar, but not 'contained'
        s = engine.run(self.conn)
        self.assertEqual((cat_of(self.conn, t), s.fuzzy_auto), ("Groceries", 1))
        row = self.conn.execute("SELECT cat_method, suggestion_note FROM transactions WHERE id=?", (t,)).fetchone()
        self.assertEqual(row[0], "fuzzy")
        self.assertIn("WHOLE FOODS MARKET", row[1])

    def test_vague_match_only_suggests(self):
        self.seed_rule_history("WHOLE FOODS MARKET", "Groceries")
        t = add_txn(self.conn, "WHOLE FOODS MKT")               # ~91%: close, but below the auto bar
        engine.run(self.conn)
        row = self.conn.execute("SELECT * FROM transactions WHERE id=?", (t,)).fetchone()
        self.assertIsNone(row["category_id"])                  # never silently applied
        self.assertEqual(row["suggested_category_id"], cats.get(self.conn, "Groceries")["id"])

    def test_unrelated_and_short_keys_get_nothing(self):
        self.seed_rule_history("WHOLE FOODS MARKET", "Groceries")
        for k in ("TACO SHACK", "WFM"):
            t = add_txn(self.conn, k)
            engine.run(self.conn)
            row = self.conn.execute("SELECT * FROM transactions WHERE id=?", (t,)).fetchone()
            self.assertEqual((row["category_id"], row["suggested_category_id"]), (None, None), k)

    def test_one_off_manual_decisions_never_auto_apply_only_suggest(self):
        add_txn(self.conn, "ACME PLUMBING SERVICE", cat="Home", method="manual")
        t = add_txn(self.conn, "ACME PLUMBING SERVICE")
        engine.run(self.conn)
        row = self.conn.execute("SELECT * FROM transactions WHERE id=?", (t,)).fetchone()
        self.assertIsNone(row["category_id"])
        self.assertEqual(row["suggested_category_id"], cats.get(self.conn, "Home")["id"])

    def test_mixed_history_merchants_are_not_references(self):
        rid = self.add("TARGET STORE", "Home")
        add_txn(self.conn, "TARGET STORE", cat="Home", method="rule", rule_id=rid)
        add_txn(self.conn, "TARGET STORE", cat="Groceries", method="manual")
        add_txn(self.conn, "TARGET STORE", cat="Clothes", method="manual")
        t = add_txn(self.conn, "TARGET STOR")                   # ~96% similar to a mixed-history merchant
        engine.run(self.conn)
        row = self.conn.execute("SELECT * FROM transactions WHERE id=?", (t,)).fetchone()
        self.assertEqual((row["category_id"], row["suggested_category_id"]), (None, None))

    def test_conflicting_near_identical_candidates_only_suggest(self):
        r1 = self.add("SMITH PHARMACY", "Medical/Wellbeing")
        r2 = self.add("SMITH PHARMACIE", "Gifts")
        add_txn(self.conn, "SMITH PHARMACY", cat="Medical/Wellbeing", method="rule", rule_id=r1)
        add_txn(self.conn, "SMITH PHARMACIE", cat="Gifts", method="rule", rule_id=r2)
        t = add_txn(self.conn, "SMITH PHARMACI")                # ~93% to one, ~97% to the other
        engine.run(self.conn)
        row = self.conn.execute("SELECT * FROM transactions WHERE id=?", (t,)).fetchone()
        self.assertIsNone(row["category_id"])                   # candidates disagree: suggestion only
        self.assertIsNotNone(row["suggested_category_id"])

    def test_no_fuzzy_flag(self):
        self.seed_rule_history("WHOLE FOODS MARKET", "Groceries")
        t = add_txn(self.conn, "WHOLE FODS MARKET")
        engine.run(self.conn, use_fuzzy=False)
        self.assertIsNone(cat_of(self.conn, t))

    def test_similarity_functions(self):
        self.assertEqual(fuzzy.ratio("ABC", "ABC"), 100)
        self.assertEqual(fuzzy.token_set("KING SOOPERS", "KING SOOPERS COLORADO"), 100)
        self.assertEqual(fuzzy.token_set("AAA", "BBB"), 0)


class TestReview(RuleBase):
    def test_groups_merge_by_merchant_and_sort_by_frequency(self):
        for _ in range(3):
            add_txn(self.conn, "KING SOOPERS COLORADO SPRICO", -2000)
        add_txn(self.conn, "FOX RUN VETERINARY", -48200)
        g = rv.pending_groups(self.conn)
        self.assertEqual([(x.key, x.n, x.total_cents) for x in g],
                         [("KING SOOPERS COLORADO SPRICO", 3, -6000), ("FOX RUN VETERINARY", 1, -48200)])

    def test_resolve_with_rule_cascades_to_variants_and_future_imports(self):
        add_txn(self.conn, "KING SOOPERS COLORADO SPRICO")
        add_txn(self.conn, "KING SOOPERS COLORADO SPRICO")
        other = add_txn(self.conn, "KING SOOPERS BAPTIST RD")
        r = rv.resolve_group(self.conn, "KING SOOPERS COLORADO SPRICO", "Groceries")
        self.assertEqual((r.rows_set, r.pattern, r.rule_created), (2, "KING SOOPERS", True))
        self.assertEqual(r.also_categorised, 1)
        self.assertEqual(cat_of(self.conn, other), "Groceries")       # variant caught by the new rule
        new_later = add_txn(self.conn, "KING SOOPERS VINE ST")
        engine.run(self.conn)
        self.assertEqual(cat_of(self.conn, new_later), "Groceries")

    def test_pattern_proposal_is_conservative_with_single_evidence(self):
        add_txn(self.conn, "PLUMBER JOE AND SONS")
        self.assertEqual(rv.propose(self.conn, "PLUMBER JOE AND SONS", cats.get(self.conn, "Home")["id"]),
                         "PLUMBER JOE AND SONS")

    def test_pattern_proposal_respects_conflicting_history(self):
        add_txn(self.conn, "SHELL OIL 1", cat="Gas/Auto", method="manual")
        add_txn(self.conn, "SHELL FLORIST", cat="Gifts", method="manual")
        add_txn(self.conn, "SHELL OIL 2")
        gas = cats.get(self.conn, "Gas/Auto")["id"]
        self.assertEqual(rv.propose(self.conn, "SHELL OIL 2", gas), "SHELL OIL")   # not just 'SHELL'

    def test_one_off_creates_no_rule(self):
        t = add_txn(self.conn, "ACME PLUMBING")
        r = rv.resolve_group(self.conn, "ACME PLUMBING", "Home", save_rule=False)
        self.assertIsNone(r.rule_id)
        self.assertEqual(rl.load_rules(self.conn), [])
        self.assertEqual(cat_of(self.conn, t), "Home")

    def test_custom_pattern_must_match_the_merchant(self):
        add_txn(self.conn, "ACME PLUMBING")
        with self.assertRaises(rl.RuleError):
            rv.resolve_group(self.conn, "ACME PLUMBING", "Home", pattern="SOMETHING ELSE")
        self.assertEqual(len(rv.pending_groups(self.conn)), 1)     # nothing half-applied

    def test_override_reports_contradicted_rule_and_check_finds_it(self):
        t = add_txn(self.conn, "KING SOOPERS")
        rid = self.add("KING SOOPERS", "Groceries")
        engine.run(self.conn)
        out = rv.set_category(self.conn, [t], "Dining Out")
        self.assertEqual(out["contradicted_rules"], {rid: 1})
        bad = rl.find_contradictions(self.conn)
        self.assertEqual([(r.id, len(rows)) for r, rows in bad], [(rid, 1)])

    def test_send_back_returns_row_to_queue(self):
        t = add_txn(self.conn, "X MARKET", cat="Groceries", method="manual")
        rv.send_back(self.conn, [t])
        self.assertIsNone(cat_of(self.conn, t))
        self.assertEqual(len(rv.pending_groups(self.conn)), 1)

    def test_preview_flags_disagreement_with_settled_rows(self):
        add_txn(self.conn, "SHELL OIL", cat="Gas/Auto", method="manual")
        pv = rl.preview_rule(self.conn, rl.make_rule(self.conn, "SHELL", "Dining Out"))
        self.assertEqual(len(pv.contradicts), 1)


class TestRulesCsv(RuleBase):
    def test_roundtrip(self):
        self.add("KING SOOPERS", "Groceries", note="x")
        self.add("AMAZON.COM", "Subscriptions", min="14.99", max="14.99")
        self.add("AMAZON", "Home", always_review=True, priority=50)
        path = self.dir / "r.csv"
        self.assertEqual(rl.export_csv(self.conn, path), 3)
        other = connect(":memory:")
        cats.seed_if_empty(other, CONFIG / "categories.toml")
        self.assertEqual(rl.import_csv(other, path), {"created": 3, "skipped_duplicates": 0})
        self.assertEqual({r.identity() for r in rl.load_rules(other)} - {r.identity() for r in rl.load_rules(self.conn)}, set())
        self.assertEqual(rl.import_csv(other, path), {"created": 0, "skipped_duplicates": 3})

    def test_import_is_all_or_nothing(self):
        p = self.write("bad.csv", "pattern,category\nKING SOOPERS,Groceries\nWHATEVER,Not A Category\nAB,Home\n")
        with self.assertRaises(rl.RuleError) as cm:
            rl.import_csv(self.conn, p)
        self.assertIn("Not A Category", str(cm.exception))
        self.assertEqual(rl.load_rules(self.conn), [])

    def test_starter_file_is_valid(self):
        self.assertEqual(rl.import_csv(self.conn, CONFIG / "starter_rules.csv")["created"], 17)


class TestBootstrap(Base):
    def setUp(self):
        super().setUp()
        self.run_import("seed.csv", LEGACY_FULL, account="Checking")
        self.lm = boot.load_label_map(CONFIG / "label_map.toml")

    def names(self):
        return {r["merchant_key"]: r["c"] for r in self.conn.execute(
            "SELECT t.merchant_key, c.name c FROM transactions t LEFT JOIN categories c ON c.id=t.category_id")}

    def test_dry_run_writes_nothing(self):
        rep = boot.bootstrap(self.conn, self.lm, dry_run=True)
        self.assertGreater(len(rep.rules_new), 5)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM rules").fetchone()[0], 0)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions WHERE category_id IS NOT NULL").fetchone()[0], 0)

    def test_rules_generalise_only_with_evidence(self):
        boot.bootstrap(self.conn, self.lm)
        pats = {r.pattern: r for r in rl.load_rules(self.conn)}
        self.assertIn("KING SOOPERS", pats)                          # 3+ variants agree
        self.assertIn("DFAS-CLEVELAND FED", pats)                    # 2 variants agree -> ONE rule, not two nested
        self.assertNotIn("DFAS-CLEVELAND FED SALARY", pats)
        self.assertNotIn("DFAS-CLEVELAND", pats)                     # a single word is not enough evidence
        self.assertNotIn("COLORADO", pats)                           # ...especially a location word
        self.assertIn("CAPITAL ONE", pats)                           # single example -> full key
        self.assertEqual(self.conn.execute("SELECT name FROM categories WHERE id=?", (pats["CAPITAL ONE"].category_id,)).fetchone()[0], "Transfer")
        for bad in ("INCLEARING CHECK", "INCLEARING"):               # inconsistent labels -> no rule
            self.assertNotIn(bad, pats)

    def test_coarse_income_label_is_split_by_a_specific_income_rule(self):
        rl.import_csv(self.conn, CONFIG / "starter_rules.csv")                 # INTEREST DEPOSIT -> Interest, FED SALARY -> Salary
        rep = boot.bootstrap(self.conn, self.lm)                                # but the old label said "Income" for both
        n = self.names()
        self.assertEqual(n["INTEREST DEPOSIT"], "Interest")
        self.assertEqual(n["DFAS-CLEVELAND FED SALARY"], "Salary")
        self.assertEqual(n["DFAS-CLEVELAND FED SALARY PPD"], "Salary")
        self.assertEqual(rep.refined, 1)                                        # only the interest row needed refining

    def test_old_labels_become_categories_and_unmapped_stay_pending(self):
        rep = boot.bootstrap(self.conn, self.lm)
        n = self.names()
        self.assertEqual(n["KING SOOPERS VINE ST"], "Groceries")
        self.assertEqual(n["CHASE MTGE WEB ONLINE PMT"], "Mortgage")
        self.assertEqual(n["PERSHING BROKERAGE PPD"], "Retirement/Investment")
        self.assertEqual(n["FCB ONLINE TRANSFER CC PAYMENT"], "Transfer")
        self.assertIsNone(n["CO DRIVER SRVS"])                       # 'Auto' left undecided
        self.assertEqual(set(rep.unmapped), {"Auto"})
        self.assertEqual(n["FSA REIMBURSEMENT EDI PYMNTS"], "FSA Reimbursement")      # both spellings, own line
        self.assertEqual(n["TRANSAMERICA INS PREM PPD"], "Insurance")     # one combined category
        self.assertEqual(n["LIBERTY NATIONAL INS. PREM PPD"], "Insurance")

    def test_inconsistent_merchant_reported_with_amount_ranges_and_rows_keep_own_labels(self):
        rep = boot.bootstrap(self.conn, self.lm)
        keys = dict(rep.ambiguous)
        self.assertIn("INCLEARING CHECK", keys)
        self.assertEqual(keys["INCLEARING CHECK"]["Day Care"], (1, 280.0, 280.0))
        self.assertEqual(keys["INCLEARING CHECK"]["Utilities"][0], 2)
        rows = self.conn.execute("SELECT c.name, t.cat_method FROM transactions t JOIN categories c ON c.id=t.category_id "
                                 "WHERE t.merchant_key = 'INCLEARING CHECK' ORDER BY t.amount_cents").fetchall()
        self.assertEqual(sorted(r[0] for r in rows), ["Day Care", "Utilities", "Utilities"])
        self.assertTrue(all(r[1] == "manual" for r in rows))

    def test_rerun_is_idempotent_and_resolving_a_label_picks_up_remaining_rows(self):
        boot.bootstrap(self.conn, self.lm)
        rules_before = self.conn.execute("SELECT COUNT(*) FROM rules").fetchone()[0]
        again = boot.bootstrap(self.conn, self.lm)
        self.assertEqual((again.rules_new, again.rows_assigned), ([], 0))
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM rules").fetchone()[0], rules_before)
        lm = dict(self.lm, auto="Gas/Auto")
        rep = boot.bootstrap(self.conn, lm)
        self.assertEqual(rep.rows_assigned, 2)
        self.assertEqual(self.names()["CO DRIVER SRVS"], "Gas/Auto")

    def test_bootstrapped_rules_categorise_a_fresh_bank_export(self):
        boot.bootstrap(self.conn, self.lm)
        self.run_import("checking.csv", CHECKING)
        engine.run(self.conn)
        row = self.conn.execute("SELECT c.name, t.cat_method FROM transactions t JOIN categories c ON c.id=t.category_id "
                                "WHERE t.profile = 'bank-checking-savings' AND t.merchant_key LIKE 'KING SOOPERS%' LIMIT 1").fetchone()
        self.assertEqual((row[0], row[1]), ("Groceries", "rule"))
        sal = self.conn.execute("SELECT c.name FROM transactions t JOIN categories c ON c.id=t.category_id "
                                "WHERE t.merchant_key LIKE 'DFAS%' AND t.profile='bank-checking-savings'").fetchone()
        self.assertEqual(sal[0], "Salary")

    def test_label_map_pointing_at_missing_category_is_rejected(self):
        with self.assertRaises(rl.RuleError):
            boot.bootstrap(self.conn, {"insurance": "Nonexistent"})

    def test_no_labels_is_a_clear_error(self):
        other = connect(":memory:")
        cats.seed_if_empty(other, CONFIG / "categories.toml")
        with self.assertRaises(rl.RuleError):
            boot.bootstrap(other, self.lm)


class TestHoldRules(RuleBase):
    """INCLEARING CHECK: always categorised by hand, one row at a time."""

    def hold(self, pattern="INCLEARING CHECK"):
        rid, _ = rl.add_rule(self.conn, rl.make_rule(self.conn, pattern, None))
        return rid

    def test_hold_rule_needs_no_category_and_forces_always_review(self):
        r = rl.make_rule(self.conn, "INCLEARING CHECK", None)
        self.assertTrue(r.hold and r.always_review)

    def test_held_rows_get_no_category_no_suggestion_and_a_visible_reason(self):
        rid = self.hold()
        t = add_txn(self.conn, "INCLEARING CHECK", -28000)
        s = engine.run(self.conn)
        row = self.conn.execute("SELECT * FROM transactions WHERE id=?", (t,)).fetchone()
        self.assertEqual((row["category_id"], row["suggested_category_id"], s.held), (None, None, 1))
        self.assertIn(f"rule #{rid}", row["suggestion_note"])
        self.assertTrue(rv.pending_groups(self.conn)[0].held)

    def test_hold_beats_fuzzy_and_other_rules_and_is_not_a_fuzzy_reference(self):
        self.hold()
        self.add("CHECK", "Utilities")                        # a general rule must not override the hold
        add_txn(self.conn, "INCLEARING CHECK", cat="Utilities", method="manual")
        near = add_txn(self.conn, "INCLEARING CHECK 2")
        engine.run(self.conn)
        row = self.conn.execute("SELECT * FROM transactions WHERE id=?", (near,)).fetchone()
        self.assertEqual((row["category_id"], row["suggested_category_id"]), (None, None))

    def test_group_resolution_is_refused_but_row_by_row_works_and_sticks(self):
        self.hold()
        a = add_txn(self.conn, "INCLEARING CHECK", -28000)
        b = add_txn(self.conn, "INCLEARING CHECK", -7586)
        engine.run(self.conn)
        with self.assertRaises(rl.RuleError) as cm:
            rv.resolve_group(self.conn, "INCLEARING CHECK", "Utilities")
        self.assertIn("held for manual review", str(cm.exception))
        rv.set_category(self.conn, [a], "Day Care")
        rv.set_category(self.conn, [b], "Utilities")
        engine.run(self.conn, reapply=True)
        self.assertEqual((cat_of(self.conn, a), cat_of(self.conn, b)), ("Day Care", "Utilities"))
        self.assertEqual(rl.find_contradictions(self.conn), [])        # a hold can't be "contradicted"

    def test_csv_roundtrip_keeps_hold_rules(self):
        self.hold()
        path = self.dir / "r.csv"
        rl.export_csv(self.conn, path)
        other = connect(":memory:")
        cats.seed_if_empty(other, CONFIG / "categories.toml")
        rl.import_csv(other, path)
        self.assertTrue(rl.load_rules(other)[0].hold)

    def test_conflicting_normal_rule_for_a_held_pattern_is_rejected(self):
        self.hold()
        with self.assertRaises(rl.RuleError):
            self.add("INCLEARING CHECK", "Utilities")

    def test_starter_rules_hold_checks_end_to_end(self):
        rl.import_csv(self.conn, CONFIG / "starter_rules.csv")
        t = add_txn(self.conn, "INCLEARING CHECK", -13254)
        engine.run(self.conn)
        self.assertIsNone(cat_of(self.conn, t))
        self.assertTrue(rv.pending_groups(self.conn)[0].held)


class TestRealWorldFormats(RuleBase):
    """Patterns taken from the real exports: the bank words the same thing several ways over time."""

    def key_cat(self, key, amount=-1000, **kw):
        t = add_txn(self.conn, key, amount, **kw)
        engine.run(self.conn)
        return cat_of(self.conn, t), self.conn.execute("SELECT * FROM transactions WHERE id=?", (t,)).fetchone()

    def setUp(self):
        super().setUp()
        rl.import_csv(self.conn, CONFIG / "starter_rules.csv")

    def test_card_payment_wording_variants_are_all_transfers(self):
        for k in ("PAYMENT - THANK YOU", "ACH PMT THANK YOU", "INTERNET PMT-THANK YOU"):
            self.assertEqual(self.key_cat(k, +100000)[0], "Transfer", k)
        for k in ("VISA WEB PAYMENT", "CAPITAL ONE WEB MOBILE PMT", "CAPITAL ONE WEB ONLINE PMT"):
            self.assertEqual(self.key_cat(k)[0], "Transfer", k)

    def test_savings_checking_transfers_both_directions_and_finance_charge(self):
        for k in ("TRANSFER FROM SAVINGS TO CHECKING", "TRANSFER FROM CHECKING TO SAVINGS"):
            self.assertEqual(self.key_cat(k)[0], "Transfer", k)
        self.assertEqual(self.key_cat("INTEREST CHARGE-PURCHASE", -2373)[0], "Fees")

    def test_plain_check_is_held_but_a_merchant_containing_the_word_is_not(self):
        cat, row = self.key_cat("CHECK")
        self.assertIsNone(cat)
        self.assertIn("held for manual review", row["suggestion_note"])
        self.assertNotIn("held", (self.key_cat("CHECKERS DRIVE IN")[1]["suggestion_note"] or ""))

    def test_bill_pay_rows_normalise_to_the_payee(self):
        from budgeter.normalize import Normalizer
        n = Normalizer.from_file(CONFIG / "normalize.toml")
        self.assertEqual(n.key("BILL PAID-CHASE HOME FINANCE C ONF #17"), "CHASE HOME FINANCE")
        self.assertEqual(n.key("BILL PAID-ENT CREDIT UNION CON F #41"), "ENT CREDIT UNION")
        self.assertEqual(n.key("BILL PAID-MOUNTAIN VIEW ELECTR IC ASSN. CONF #42"), "MOUNTAIN VIEW ELECTR IC ASSN")
        self.assertEqual(n.key("KING SOOPERS CONFERENCE ROOM"), "KING SOOPERS CONFERENCE ROOM")   # not cut


class TestBankCategorySuggestions(RuleBase):
    def test_map_loads_skips_blanks_and_unknown_and_never_auto_applies(self):
        from budgeter import bankmap
        r = bankmap.load_toml(self.conn, CONFIG / "bank_category_map.toml")
        self.assertGreater(r["loaded"], 10)
        self.assertEqual(sorted(r["skipped"])[:2], ["Computer Related", "Education"])         # blank = no suggestion
        t = add_txn(self.conn, "FOX RUN VETERINARY", -48200)
        self.conn.execute("UPDATE transactions SET bank_category = 'Pet Care' WHERE id = ?", (t,))
        engine.run(self.conn)
        row = self.conn.execute("SELECT * FROM transactions WHERE id=?", (t,)).fetchone()
        self.assertIsNone(row["category_id"])                                                  # a suggestion, not a decision
        self.assertEqual(row["suggested_category_id"], cats.get(self.conn, "Pets")["id"])
        self.assertIn("bank category: Pet Care", row["suggestion_note"])
        self.assertEqual(rv.pending_groups(self.conn)[0].suggested_name, "Pets")

    def test_rules_beat_the_bank_label_and_unmapped_labels_get_nothing(self):
        from budgeter import bankmap
        bankmap.load_toml(self.conn, CONFIG / "bank_category_map.toml")
        self.add("KING SOOPERS", "Groceries")
        a = add_txn(self.conn, "KING SOOPERS", -1000)
        b = add_txn(self.conn, "SOME TUTOR", -5000)
        self.conn.execute("UPDATE transactions SET bank_category = 'Household' WHERE id = ?", (a,))
        self.conn.execute("UPDATE transactions SET bank_category = 'Education' WHERE id = ?", (b,))
        engine.run(self.conn)
        self.assertEqual(cat_of(self.conn, a), "Groceries")
        self.assertEqual(self.conn.execute("SELECT suggested_category_id FROM transactions WHERE id=?", (b,)).fetchone()[0], None)

    def test_suggestion_survives_resolving_other_merchants(self):
        from budgeter import bankmap
        bankmap.load_toml(self.conn, CONFIG / "bank_category_map.toml")
        a, b = add_txn(self.conn, "VET ONE", -100), add_txn(self.conn, "OTHER SHOP", -100)
        self.conn.execute("UPDATE transactions SET bank_category = 'Pet Care' WHERE id = ?", (a,))
        engine.run(self.conn)
        rv.resolve_group(self.conn, "OTHER SHOP", "Gifts")                                    # runs the engine again
        self.assertIsNotNone(self.conn.execute("SELECT suggested_category_id FROM transactions WHERE id=?", (a,)).fetchone()[0])


class TestInsuranceMerge(Base):
    def test_new_databases_have_one_insurance_category(self):
        names = [c["name"] for c in cats.list_categories(self.conn)]
        self.assertIn("Insurance", names)
        self.assertFalse([n for n in names if "Insurance" in n and n != "Insurance"])

    def test_existing_database_with_three_insurance_categories_can_be_merged(self):
        self.conn.execute("DELETE FROM categories WHERE name = 'Insurance'")      # mimic a pre-merge database
        for n in ("Auto Insurance", "Home Owners Insurance", "Life Insurance"):
            cats.add(self.conn, n, "spending")
        a = add_txn(self.conn, "LIBERTY NATIONAL", cat="Auto Insurance", method="manual")
        b = add_txn(self.conn, "STATE FARM", cat="Home Owners Insurance", method="manual")
        c = add_txn(self.conn, "TRANSAMERICA", cat="Life Insurance", method="manual")
        cats.rename(self.conn, "Auto Insurance", "Insurance")                     # the documented upgrade steps
        cats.merge(self.conn, "Home Owners Insurance", "Insurance")
        cats.merge(self.conn, "Life Insurance", "Insurance")
        self.assertEqual({cat_of(self.conn, x) for x in (a, b, c)}, {"Insurance"})
        self.assertEqual([x["name"] for x in cats.list_categories(self.conn) if "Insurance" in x["name"]], ["Insurance"])


class TestMigrationV3(unittest.TestCase):
    def test_v2_database_upgrades_keeps_rules_and_allows_hold_rules(self):
        from budgeter.db import SCHEMA_V2
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "v2.db"
            raw = sqlite3.connect(path)
            raw.executescript(SCHEMA_V1)
            raw.executescript(SCHEMA_V2)
            raw.execute("PRAGMA user_version = 2")
            raw.execute("INSERT INTO categories(id, name, type) VALUES (1, 'Groceries', 'spending')")
            raw.execute("INSERT INTO accounts(id, name) VALUES (1, 'Checking')")
            raw.execute("INSERT INTO import_log(id,file_name,file_sha256,profile,profile_version,rows_read,rows_added,rows_duplicate)"
                        " VALUES (1,'f','s','p',1,1,1,0)")
            raw.execute("INSERT INTO rules(id, pattern, category_id, always_review, source) VALUES (7, 'KING SOOPERS', 1, 0, 'review')")
            raw.execute("INSERT INTO transactions(account_id,import_id,txn_date,description,merchant_key,amount_cents,profile,dedupe_key,"
                        "category_id,cat_method,rule_id,needs_review) VALUES (1,1,'2026-01-01','D','KING SOOPERS',-100,'p','k',1,'rule',7,0)")
            raw.commit()
            raw.close()
            conn = connect(path)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 6)
            r = conn.execute("SELECT * FROM rules WHERE id = 7").fetchone()
            self.assertEqual((r["pattern"], r["source"], r["category_id"]), ("KING SOOPERS", "review", 1))
            self.assertEqual(conn.execute("SELECT rule_id FROM transactions").fetchone()[0], 7)   # link survived
            conn.execute("INSERT INTO rules(pattern, category_id, always_review) VALUES ('CHECK', NULL, 1)")
            with self.assertRaises(sqlite3.IntegrityError):                                      # hold must be always-review
                conn.execute("INSERT INTO rules(pattern, category_id, always_review) VALUES ('X', NULL, 0)")
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])


class TestMigration(unittest.TestCase):
    def test_v1_database_upgrades_in_place_and_keeps_data(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "old.db"
            raw = sqlite3.connect(path)
            raw.executescript(SCHEMA_V1)
            raw.execute("PRAGMA user_version = 1")
            raw.execute("INSERT INTO accounts(id, name) VALUES (1, 'Checking')")
            raw.execute("INSERT INTO import_log(id,file_name,file_sha256,profile,profile_version,rows_read,rows_added,rows_duplicate)"
                        " VALUES (1,'f','s','p',1,1,1,0)")
            raw.execute("INSERT INTO transactions(account_id,import_id,txn_date,description,merchant_key,amount_cents,profile,dedupe_key)"
                        " VALUES (1,1,'2026-01-01','D','D',-100,'p','k')")
            raw.commit()
            raw.close()
            conn = connect(path)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 6)
            row = conn.execute("SELECT * FROM transactions").fetchone()
            self.assertEqual((row["amount_cents"], row["suggested_category_id"]), (-100, None))
            conn.execute("INSERT INTO categories(name,type) VALUES ('X','spending')")
            conn.execute("INSERT INTO rules(pattern,category_id) VALUES ('ABC',1)")
            self.assertEqual(conn.execute("SELECT match_field, source FROM rules").fetchone()[:], ("merchant_key", "manual"))


class TestMigrationV5(unittest.TestCase):
    def test_v4_reimbursement_categories_become_income_and_data_survives(self):
        from budgeter.db import MIGRATIONS
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "v4.db"
            raw = sqlite3.connect(path)
            for v in (1, 2, 3, 4):
                step = MIGRATIONS[v]
                raw.executescript(step) if isinstance(step, str) else step(raw)
            raw.execute("PRAGMA user_version = 4")
            raw.execute("INSERT INTO categories(id, name, type) VALUES (1, 'FSA Reimbursement', 'reimbursement'), (2, 'Groceries', 'spending')")
            raw.execute("INSERT INTO accounts(id, name) VALUES (1, 'Checking')")
            raw.execute("INSERT INTO import_log(id,file_name,file_sha256,profile,profile_version,rows_read,rows_added,rows_duplicate)"
                        " VALUES (1,'f','s','p',1,1,1,0)")
            raw.execute("INSERT INTO transactions(account_id,import_id,txn_date,description,merchant_key,amount_cents,profile,dedupe_key,category_id)"
                        " VALUES (1,1,'2026-01-01','D','D',56000,'p','k',1)")
            raw.commit()
            raw.close()
            conn = connect(path)
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], 6)
            self.assertEqual(conn.execute("SELECT type FROM categories WHERE id = 1").fetchone()[0], "income")
            self.assertEqual(conn.execute("SELECT category_id FROM transactions").fetchone()[0], 1)      # link survived
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO categories(name, type) VALUES ('X', 'reimbursement')")
            self.assertEqual(conn.execute("PRAGMA foreign_key_check").fetchall(), [])


class TestCliFlow(unittest.TestCase):
    def run_cli(self, home, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main(["--home", str(home), *args])
            except SystemExit as e:
                code = e.code
                if isinstance(code, str):
                    err.write(code)
        return code, out.getvalue() + err.getvalue()

    def test_end_to_end(self):
        import shutil
        with tempfile.TemporaryDirectory() as d:
            home = Path(d)
            shutil.copytree(CONFIG, home / "config")
            (home / "in").mkdir()
            (home / "in" / "checking.csv").write_text(CHECKING)
            self.assertEqual(self.run_cli(home, "init")[0], 0)
            self.assertEqual(self.run_cli(home, "rules", "import", str(home / "config" / "starter_rules.csv"))[0], 0)
            code, out = self.run_cli(home, "import", str(home / "in" / "checking.csv"), "--yes")
            self.assertEqual(code, 0, out)
            self.assertIn("categorised by rules", out)
            self.assertIn("still need a category", out)
            code, out = self.run_cli(home, "txns", "--unreviewed")
            self.assertIn("KING SOOPERS", out)
            self.assertIn("? Home", out)                                  # Amazon's pending suggestion
            code, out = self.run_cli(home, "rules", "add", "KING SOOPERS", "--category", "Groceries")
            self.assertEqual(code, 0, out)
            self.assertIn("matches 2 transactions", out)
            code, out = self.run_cli(home, "apply")
            self.assertIn("2", out)
            code, out = self.run_cli(home, "txns", "--category", "Groceries")
            self.assertEqual(out.count("KING SOOPERS"), 2)
            code, out = self.run_cli(home, "rules", "add", "KING SOOPERS", "--category", "Dining Out")
            self.assertNotEqual(code, 0)
            self.assertIn("already uses", out)
            code, out = self.run_cli(home, "rules", "add", "AB", "--category", "Dining Out")
            self.assertNotEqual(code, 0)                                   # too short
            self.assertIn("too short", out)
            code, out = self.run_cli(home, "set-category", "1", "--category", "Gifts")
            self.assertEqual(code, 0, out)
            self.assertIn("rules check", out)                              # contradicts the Groceries rule
            code, out = self.run_cli(home, "rules", "check")
            self.assertIn("contradicted", out)


if __name__ == "__main__":
    unittest.main()
