import unittest

from budgeter import categories as cats
from budgeter import maintenance
from budgeter import rules as rl

from test_budgeter import CONFIG, Base
from test_rules import add_txn, cat_of

RAW = "PAR*SMOOTHIE KING SK18 1358 INTERQUEST PKWY CARD# 8742 05/05"
OLD_KEY = "PAR KING SK18 INTERQUEST PKWY"          # what the old, buggy normalizer produced
NEW_KEY = "SMOOTHIE KING INTERQUEST PKWY"


class TestRenormalize(Base):
    def seed(self):
        """Rows and a rule as they exist in a database created before the fix."""
        rid, _ = rl.add_rule(self.conn, rl.make_rule(self.conn, OLD_KEY, "Dining Out"))
        done = add_txn(self.conn, OLD_KEY, -850, desc=RAW, cat="Dining Out", method="rule", rule_id=rid)
        pending = add_txn(self.conn, OLD_KEY, -910, desc=RAW)
        other = add_txn(self.conn, "KING SOOPERS", -2000, desc="KING SOOPERS #9876 CARD# 1234 09/30/26", cat="Groceries", method="manual")
        return rid, done, pending, other

    def key_of(self, tid):
        return self.conn.execute("SELECT merchant_key FROM transactions WHERE id = ?", (tid,)).fetchone()[0]

    def test_dry_run_reports_and_writes_nothing(self):
        rid, done, pending, other = self.seed()
        r = maintenance.renormalize(self.conn, CONFIG, dry_run=True)
        self.assertEqual((r["rows"], r["changed"]), (3, 2))
        self.assertEqual(r["pairs"], [(OLD_KEY, NEW_KEY, 2)])
        self.assertEqual(r["migrated"], [(rid, OLD_KEY, NEW_KEY)])
        self.assertEqual(self.key_of(done), OLD_KEY)                                   # untouched
        self.assertEqual(self.conn.execute("SELECT pattern FROM rules").fetchone()[0], OLD_KEY)

    def test_keys_are_repaired_categories_are_kept_and_the_rule_follows_its_merchant(self):
        rid, done, pending, other = self.seed()
        r = maintenance.renormalize(self.conn, CONFIG)
        self.assertEqual((self.key_of(done), self.key_of(pending), self.key_of(other)), (NEW_KEY, NEW_KEY, "KING SOOPERS"))
        self.assertEqual(cat_of(self.conn, done), "Dining Out")                        # a decision is never changed here
        self.assertEqual(cat_of(self.conn, other), "Groceries")
        self.assertEqual(self.conn.execute("SELECT pattern FROM rules WHERE id = ?", (rid,)).fetchone()[0], NEW_KEY)
        self.assertEqual(cat_of(self.conn, pending), "Dining Out")                     # the moved rule now catches the pending row
        self.assertEqual(r["affected_rules"], [])                                      # nothing was left matching less than before

    def test_it_is_idempotent(self):
        self.seed()
        maintenance.renormalize(self.conn, CONFIG)
        again = maintenance.renormalize(self.conn, CONFIG)
        self.assertEqual((again["changed"], again["migrated"]), (0, []))

    def test_an_ambiguous_rule_is_reported_not_guessed(self):
        # two Etsy sellers used to share one key; under the repaired normalizer they are two keys
        key = "ETSY, INC. ETSY.COM WWW.ETSY.COM"
        rid, _ = rl.add_rule(self.conn, rl.make_rule(self.conn, key, "Gifts"))
        for raw in ("ETSY, INC. ETSY.COM*MULTIPLEPRODS WWW.ETSY.COM", "ETSY, INC. ETSY.COM*VINTAGEGOODS WWW.ETSY.COM"):
            add_txn(self.conn, key, -3000, desc=raw)
        r = maintenance.renormalize(self.conn, CONFIG)
        self.assertEqual(r["migrated"], [])                                           # two possible new keys: do not pick one
        self.assertEqual([(x["rule_id"], x["before"], x["after"]) for x in r["affected_rules"]], [(rid, 2, 0)])
        self.assertEqual(self.conn.execute("SELECT pattern FROM rules WHERE id = ?", (rid,)).fetchone()[0], key)

    def test_description_based_rules_are_untouched(self):
        rid, _ = rl.add_rule(self.conn, rl.make_rule(self.conn, "SMOOTHIE KING", "Dining Out", match_field="description"))
        add_txn(self.conn, OLD_KEY, -850, desc=RAW)
        r = maintenance.renormalize(self.conn, CONFIG)
        self.assertEqual((r["migrated"], r["affected_rules"]), ([], []))
        self.assertEqual(self.conn.execute("SELECT pattern FROM rules WHERE id = ?", (rid,)).fetchone()[0], "SMOOTHIE KING")

    def test_a_moved_rule_never_duplicates_an_existing_one(self):
        rl.add_rule(self.conn, rl.make_rule(self.conn, NEW_KEY, "Dining Out"))
        old, _ = rl.add_rule(self.conn, rl.make_rule(self.conn, OLD_KEY, "Dining Out"))
        add_txn(self.conn, OLD_KEY, -850, desc=RAW)
        r = maintenance.renormalize(self.conn, CONFIG)
        self.assertEqual(r["migrated"], [])                                           # the target rule already exists
        self.assertEqual(self.conn.execute("SELECT pattern FROM rules WHERE id = ?", (old,)).fetchone()[0], OLD_KEY)

    def test_cli_runs(self):
        import io
        import shutil
        from contextlib import redirect_stdout
        from pathlib import Path
        from budgeter.cli import main
        home = self.dir / "home"
        shutil.copytree(CONFIG, home / "config")
        out = io.StringIO()
        with redirect_stdout(out):
            main(["--home", str(home), "init"])
            code = main(["--home", str(home), "renormalize", "--dry-run"])
        self.assertEqual(code, 0)
        self.assertIn("0 of 0 rows", out.getvalue())


if __name__ == "__main__":
    unittest.main()
