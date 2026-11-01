import tempfile
import unittest
from pathlib import Path

from budgeter import categories as cats
from budgeter import importer as imp
from budgeter.db import connect
from budgeter.normalize import Normalizer
from budgeter.profiles import detect, load_profile, load_profiles
from budgeter.sniff import guess_profile
from budgeter.transforms import TransformError, parse_date, parse_money

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config"

CHECKING = '''"Account Name","Processed Date","Description","Check Number","Credit or Debit","Amount"
"Checking",2026-09-30,"KING SOOPERS #9876 COLORADO SPRICO CARD# 1234  09/30/26 11:18 POS DEB  10105848",,"Debit",19.12
"Checking",2026-09-30,"AMAZON.COM*5138C5DO1 AMAZON.COM CARD# 1235  09/29/26 19:13 POS DEB  15C0R4EI",,"Debit",95.95
"Checking",2026-09-30,"INTEREST DEPOSIT",,"Credit",0.01
"Checking",2026-09-30,"KING SOOPERS #9876 COLORADO SPRICO CARD# 1234  09/30/26 11:27 POS DEB  10214529",,"Debit",44.33
"Checking",2026-09-23,"DFAS-CLEVELAND FED SALARY PPD   EFF DATE: 09/25/26 COMP ID: 33344441004",,"Credit",1234.56
"Checking",2026-09-21,"TRANSFER FROM SAVINGS TO  CHECKING",,"Credit",1000.00
"Checking",2026-09-21,"VISA WEB  DESC: PAYMENT EFF DATE: 09/21/26 INDV: XXXXX X XXXXXXX",,"Debit",1234.90
"Checking",2026-09-21,"SWEEP TRANSFER FROM DEPOSIT ACCT NO.          0000456-D",,"Credit",76.57
"Checking",2026-09-21,"CAPITAL ONE WEB  DESC: MOBILE PMT EFF DATE: 09/18/26 INDV: xxxxx x xxxxxxx",,"Debit",250.00
"Checking",2026-09-22,"COFFEE SHOP",,"Debit",5.00
"Checking",2026-09-22,"COFFEE SHOP",,"Debit",5.00
'''

SAVINGS = '''"Account Name","Processed Date","Description","Check Number","Credit or Debit","Amount"
"Savings",2026-09-30,"INTEREST DEPOSIT",,"Credit",0.41
"Savings",2026-09-21,"SWEEP TRANSFER TO DEPOSIT ACCT NO.          0000123-D",,"Debit",76.57
"Savings",2026-09-21,"EXCESS MMKT TRANSACTION FEE",,"Debit",10.00
"Savings",2026-09-21,"TRANSFER FROM SAVINGS TO  CHECKING",,"Debit",1000.00
'''

# Trailing comma on every data row (one more cell than the header); tab inside the reference.
CC = (
    'Account Number,Cardholder Name,Trans Date,Posting Date,Type,Category,Merchant Name,Merchant City,'
    'Merchant State,Amount,Reference Number,Tran Type,MCC Code,MCC Description\n'
    '"XXXX-4785","JANE Q PUBLIC","10/04/2026","10/05/2026","Debit","Clothing","SP HOPEPLUM              ",'
    '"HOPEANDPLUM.C","MN ","$211.00","24492166278100006789843\t","Purchase","5699","Misc Apparel",\n'
    '"XXXX-4785","JANE Q PUBLIC","10/01/2026","10/02/2026","Debit","Pet Care","FOX RUN VETERINARY HOSPI ",'
    '"MONUMENT     ","CO ","$482.00","24801976274915734041254\t","Purchase","0742","Veterinary Services",\n'
    '"XXXX-4785","JANE Q PUBLIC","09/20/2026","09/20/2026","Credit","Payments and Fees","INTERNET PMT-THANK YOU   ",'
    '"TAMPA        ","   ","($2,129.90)","1675268863             \t","Payment","6010","Financial Institutions",\n'
)

LEGACY = '''Date,Cleaned_Description,Amount,Balance,Category
01/21/2025,CAPITAL ONE,-$191.14,"$4,248.85",CC Payment
01/17/2025,KING SOOPERS # 1070 BAPTIST RD,-$80.96,"$4,439.99",Groceries
01/15/2025,DFAS-CLEVELAND FED SALARY,"$2,835.08","$4,701.29",Income
01/07/2025,FCB Online Transfer CC Payment,"-$2,000.00","$2,397.65",CC Payment
'''

SPLIT = '''Posted,Payee,Withdrawal,Deposit,Balance
2026-01-02,Rent LLC,1500.00,,3000.00
2026-01-03,Employer Inc,,2500.00,5500.00
'''


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.conn = connect(":memory:")
        cats.seed_if_empty(self.conn, CONFIG / "categories.toml")
        self.profiles, errs = load_profiles(CONFIG / "profiles")
        self.assertEqual(errs, [])
        self.norm = Normalizer.from_file(CONFIG / "normalize.toml")

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        p = self.dir / name
        p.write_text(text, encoding="utf-8")
        return p

    def run_import(self, name, text, account=None, profile=None):
        path = self.write(name, text)
        headers, rows, sha = imp.read_table(path)
        det = profile or detect(headers, self.profiles).profile
        self.assertIsNotNone(det, f"no profile detected for {name}")
        res = imp.parse_rows(det, headers, rows, self.norm)
        rep = imp.validate(res)
        self.assertEqual(rep.errors, [], rep.errors)
        plans = imp.plan_accounts(self.conn, det, res.rows, account)
        for p in plans.values():
            if p.needs_name:
                imp.assign_name(self.conn, p, account or "Test Account")
        out = imp.commit(self.conn, det, res, plans, name, sha)
        return det, res, out


class TestTransforms(unittest.TestCase):
    def test_money(self):
        for s, c in [("$1,234.50", 123450), ("($2,129.90)", -212990), ("-$191.14", -19114),
                     ("19.12", 1912), ("$-5.00", -500), ("5.00-", -500), ("0.01", 1), (".5", 50)]:
            self.assertEqual(parse_money(s), c, s)
        for bad in ["", "abc", "1.2.3", "NaN"]:
            with self.assertRaises(TransformError):
                parse_money(bad)

    def test_date(self):
        self.assertEqual(parse_date("09/29/26", ["%m/%d/%y"]), "2026-09-29")
        with self.assertRaises(TransformError):
            parse_date("13/45/26", ["%m/%d/%y"])


class TestNormalizer(Base):
    def test_keys(self):
        cases = {
            "KING SOOPERS #9876 COLORADO SPRICO CARD# 1234  09/30/26 11:18 POS DEB  10105848": "KING SOOPERS COLORADO SPRICO",
            "AMAZON.COM*5138C5DO1 AMAZON.COM CARD# 1235  09/29/26 19:13 POS DEB  15C0R4EI": "AMAZON.COM",
            "SP HOPEPLUM": "HOPEPLUM",
            "SQ *BLUE BOTTLE 0423 SAN FRANCISCO CA": "BLUE BOTTLE SAN FRANCISCO CA",
            "VISA WEB  DESC: PAYMENT EFF DATE: 09/21/26 INDV: XXXXX X XXXXXXX": "VISA WEB PAYMENT",
            "DFAS-CLEVELAND FED SALARY PPD   EFF DATE: 09/25/26 COMP ID: 33344441004": "DFAS-CLEVELAND FED SALARY PPD",
            "SWEEP TRANSFER FROM DEPOSIT ACCT NO.          0000456-D": "SWEEP TRANSFER FROM DEPOSIT ACCT",
            "TRANSFER FROM SAVINGS TO  CHECKING": "TRANSFER FROM SAVINGS TO CHECKING",
            "INCLEARING CHECK (#995321)": "INCLEARING CHECK",
            "7-ELEVEN 1234": "7-ELEVEN",
            # an asterisk followed by a plain word is the MERCHANT, not an order id (a bug found in real data)
            "PAR*SMOOTHIE KING SK18 1358 INTERQUEST PKWY CARD# 8742 05/05": "SMOOTHIE KING INTERQUEST PKWY",
            "GOOGLE *YOUTUBE PREMIUM CARD# 1 01/01": "GOOGLE YOUTUBE PREMIUM",
            "NETFLIX*MONTHLY SUB CARD# 1": "NETFLIX MONTHLY SUB",
            "AMZN MKTP US*2K4TY8 CARD# 5": "AMZN MKTP US",                     # real order ids (they contain digits) still go
            # store codes (letters + digits) are location noise; short names with one digit are not
            "MCDONALD S F10217 S HWY": "MCDONALD S HWY",
            "PAPA MURPHY S CO063 OL W. BAPTIST RD": "PAPA MURPHY S OL W. BAPTIST RD",
            "H2O SHOP": "H2O SHOP",
            "PS5 STORE": "PS5 STORE",
        }
        for raw, want in cases.items():
            self.assertEqual(self.norm.key(raw), want, raw)


class TestDetection(Base):
    def test_each_format_finds_its_profile(self):
        for name, text, want in [("a.csv", CHECKING, "bank-checking-savings"), ("b.csv", CC, "cc-statement"),
                                 ("c.csv", LEGACY, "legacy-seed"), ("d.csv", SAVINGS, "bank-checking-savings")]:
            headers, _, _ = imp.read_table(self.write(name, text))
            self.assertEqual(detect(headers, self.profiles).profile.name, want)

    def test_unknown_format_detects_nothing(self):
        headers, _, _ = imp.read_table(self.write("x.csv", SPLIT))
        self.assertIsNone(detect(headers, self.profiles).profile)


class TestChecking(Base):
    def test_import_signs_dates_refs(self):
        self.run_import("checking.csv", CHECKING)
        q = lambda sql: self.conn.execute(sql).fetchall()
        rows = {r["description"][:12]: r for r in q("SELECT * FROM transactions")}
        self.assertEqual(rows["AMAZON.COM*5"]["txn_date"], "2026-09-29")          # from CARD# stamp
        self.assertEqual(rows["AMAZON.COM*5"]["posted_date"], "2026-09-30")
        self.assertEqual(rows["AMAZON.COM*5"]["amount_cents"], -9595)
        self.assertEqual(rows["AMAZON.COM*5"]["source_ref"], "15C0R4EI")
        self.assertEqual(rows["DFAS-CLEVELA"]["txn_date"], "2026-09-25")           # EFF DATE after processed
        self.assertEqual(rows["DFAS-CLEVELA"]["amount_cents"], 123456)
        self.assertEqual(rows["INTEREST DEP"]["txn_date"], "2026-09-30")           # fallback to processed
        self.assertEqual(rows["CAPITAL ONE "]["txn_date"], "2026-09-18")
        self.assertEqual(rows["CAPITAL ONE "]["amount_cents"], -25000)
        self.assertEqual(rows["TRANSFER FRO"]["amount_cents"], 100000)
        self.assertEqual(q("SELECT name FROM accounts")[0]["name"], "Checking")

    def test_reimport_adds_nothing_but_identical_same_day_rows_both_survive(self):
        _, _, first = self.run_import("checking.csv", CHECKING)
        self.assertEqual(first["added"], 11)          # includes the two identical COFFEE SHOP rows
        _, _, again = self.run_import("checking2.csv", CHECKING)
        self.assertEqual((again["added"], again["duplicates"]), (0, 11))

    def test_overlapping_export_only_adds_new_rows(self):
        self.run_import("a.csv", CHECKING)
        extra = CHECKING + '"Checking",2026-10-01,"NEW STORE",,"Debit",9.99\n'
        _, _, out = self.run_import("b.csv", extra)
        self.assertEqual(out["added"], 1)

    def test_savings_shares_profile_and_makes_second_account(self):
        self.run_import("checking.csv", CHECKING)
        self.run_import("savings.csv", SAVINGS)
        names = [r["name"] for r in self.conn.execute("SELECT name FROM accounts ORDER BY name")]
        self.assertEqual(names, ["Checking", "Savings"])


class TestCreditCard(Base):
    def test_ragged_rows_signs_keyed_account_and_privacy(self):
        _, res, out = self.run_import("cc.csv", CC, account="Visa")
        self.assertEqual(out["added"], 3)
        rows = {r["description"][:6]: r for r in self.conn.execute("SELECT * FROM transactions")}
        self.assertEqual(rows["SP HOP"]["amount_cents"], -21100)
        self.assertEqual(rows["INTERN"]["amount_cents"], 212990)     # payment: ($2,129.90) + Credit -> positive
        self.assertEqual(rows["SP HOP"]["source_ref"], "24492166278100006789843")
        self.assertEqual(rows["SP HOP"]["txn_date"], "2026-10-04")
        self.assertEqual(rows["SP HOP"]["posted_date"], "2026-10-05")
        self.assertEqual(rows["SP HOP"]["mcc"], "5699")
        self.assertEqual(self.conn.execute("SELECT key FROM accounts").fetchone()["key"], "cc-statement:4785")
        blob = " ".join(str(tuple(r)) for r in self.conn.execute("SELECT * FROM transactions"))
        blob += " ".join(str(tuple(r)) for r in self.conn.execute("SELECT * FROM accounts"))
        self.assertNotIn("PUBLIC", blob)       # cardholder name dropped
        self.assertNotIn("XXXX", blob)         # only last 4 kept

    def test_second_import_remembers_card(self):
        self.run_import("cc.csv", CC, account="Visa")
        headers, rows, _ = imp.read_table(self.write("cc2.csv", CC))
        prof = detect(headers, self.profiles).profile
        res = imp.parse_rows(prof, headers, rows, self.norm)
        plans = imp.plan_accounts(self.conn, prof, res.rows)
        self.assertFalse(any(p.needs_name for p in plans.values()))
        self.assertEqual(next(iter(plans.values())).name, "Visa")


class TestValidation(Base):
    def test_sign_disagreement_blocks(self):
        bad = CC.replace('"($2,129.90)"', '"$2,129.90"')
        headers, rows, _ = imp.read_table(self.write("bad.csv", bad))
        prof = detect(headers, self.profiles).profile
        rep = imp.validate(imp.parse_rows(prof, headers, rows, self.norm))
        self.assertTrue(any("disagree" in e for e in rep.errors))

    def test_bad_date_blocks_by_default_but_can_be_tolerated(self):
        bad = CHECKING + '"Checking",2026-13-45,"JUNK",,"Debit",1.00\n'
        headers, rows, _ = imp.read_table(self.write("bad.csv", bad))
        prof = detect(headers, self.profiles).profile
        res = imp.parse_rows(prof, headers, rows, self.norm)
        self.assertEqual(len(res.errors), 1)
        self.assertTrue(imp.validate(res).errors)
        self.assertFalse(imp.validate(res, max_error_rate=0.2).errors)

    def test_unknown_direction_value_is_an_error_row(self):
        bad = CHECKING + '"Checking",2026-10-01,"X",,"Sideways",1.00\n'
        headers, rows, _ = imp.read_table(self.write("bad.csv", bad))
        res = imp.parse_rows(detect(headers, self.profiles).profile, headers, rows, self.norm)
        self.assertIn("direction", res.errors[0][1])

    def test_empty_file(self):
        headers, rows, _ = imp.read_table(self.write("e.csv", "A,B\n"))
        self.assertTrue(imp.validate(imp.ParseResult()).errors)


class TestLegacy(Base):
    def test_prompt_account_signed_amounts_and_old_labels_kept(self):
        self.run_import("seed.csv", LEGACY, account="Checking")
        r = self.conn.execute("SELECT * FROM transactions WHERE description LIKE 'CAPITAL%'").fetchone()
        self.assertEqual(r["amount_cents"], -19114)
        import json
        self.assertEqual(json.loads(r["extras"]), {"Balance": "$4,248.85", "Category": "CC Payment"})
        self.assertEqual(self.conn.execute("SELECT merchant_key FROM transactions WHERE description LIKE 'KING%'")
                         .fetchone()[0], "KING SOOPERS BAPTIST RD")


class TestSniff(Base):
    def _roundtrip(self, text, name):
        path = self.write(f"{name}.csv", text)
        headers, rows, _ = imp.read_table(path)
        toml, notes = guess_profile(headers, rows, name, path.name)
        p = self.write(f"{name}.toml", toml)
        prof = load_profile(p)
        res = imp.parse_rows(prof, headers, rows, self.norm)
        self.assertEqual(res.errors, [])
        return prof, res, notes

    def test_cc_guess_matches_hand_written_profile(self):
        prof, res, _ = self._roundtrip(CC, "guess-cc")
        self.assertEqual(prof.account.source, "keyed")
        self.assertIn("Cardholder Name", prof.drop)
        self.assertEqual([r.amount_cents for r in res.rows], [-21100, -48200, 212990])
        self.assertEqual(prof.amount.negative_means, "credit")

    def test_checking_guess(self):
        prof, res, _ = self._roundtrip(CHECKING, "guess-chk")
        self.assertEqual(prof.account.source, "column")
        self.assertEqual(res.rows[0].amount_cents, -1912)

    def test_split_debit_credit_columns(self):
        prof, res, _ = self._roundtrip(SPLIT, "guess-split")
        self.assertEqual([r.amount_cents for r in res.rows], [-150000, 250000])
        self.assertEqual(prof.account.source, "prompt")

    def test_legacy_guess_uses_signed_amounts(self):
        prof, res, notes = self._roundtrip(LEGACY, "guess-legacy")
        self.assertIsNone(prof.direction)
        self.assertEqual(res.rows[0].amount_cents, -19114)


class TestCategories(Base):
    def test_seed_and_edit(self):
        self.assertEqual(len(cats.list_categories(self.conn)), 25)
        self.assertEqual(cats.get(self.conn, "Retirement/Investment")["type"], "spending")
        self.assertEqual(cats.get(self.conn, "Transfer")["type"], "transfer")
        cats.rename(self.conn, "Gifts", "Presents")
        cats.add(self.conn, "Charity", "spending")
        with self.assertRaises(cats.CategoryError):
            cats.add(self.conn, "charity", "spending")      # case-insensitive uniqueness

    def test_merge_moves_transactions_and_archives(self):
        self.run_import("checking.csv", CHECKING)
        gifts, ent = cats.get(self.conn, "Gifts")["id"], cats.get(self.conn, "Entertainment")["id"]
        self.conn.execute("UPDATE transactions SET category_id = ? WHERE id <= 3", (gifts,))
        r = cats.merge(self.conn, "Gifts", "Entertainment")
        self.assertEqual(r["transactions"], 3)
        self.assertEqual(self.conn.execute("SELECT COUNT(*) FROM transactions WHERE category_id = ?", (ent,)).fetchone()[0], 3)
        self.assertNotIn("Gifts", [c["name"] for c in cats.list_categories(self.conn)])


class TestProfileLoading(unittest.TestCase):
    def test_typos_are_caught(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "bad.toml"
            p.write_text('name="x"\ndetect_headers=["A"]\n[account]\nsource="prompt"\n'
                         '[fields.description]\ncol="A"\nclen=["strip"]\n[amount]\ncol="B"\n')
            with self.assertRaises(Exception) as cm:
                load_profile(p)
            self.assertIn("clen", str(cm.exception))

    def test_missing_columns_reported(self):
        prof = load_profile(CONFIG / "profiles" / "cc-statement.toml")
        self.assertIn("Trans Date", prof.missing_columns(["Posting Date", "Amount"]))


if __name__ == "__main__":
    unittest.main()
