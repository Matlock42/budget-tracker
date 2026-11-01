# budgeter - local budget importer and categoriser (milestones 1-3a)

Imports bank CSVs into a local SQLite database through swappable **profiles**.
Everything stays on your machine. Standard library only; Python 3.11+.

## Quick start

    python -m budgeter init                          # create data/budget.db, load 25 categories
    python -m budgeter import data/export.csv --dry-run   # preview: nothing is written
    python -m budgeter import data/export.csv        # preview, then confirm
    python -m budgeter stats                         # per-account totals + import history
    python -m budgeter profiles                      # list known formats
    python -m budgeter categories list

Run `python -m unittest discover -s tests` to run the tests.

## When a bank changes its format (or you open a new card)

The importer matches the file's column headers against every profile in `config/profiles/`.
No match? It tells you, and:

    python -m budgeter profile-draft new-export.csv --name newbank-2027

writes a *draft* profile (guessed from header names and what the values look like), lists
what it assumed, and you review/edit the TOML. Then `import --dry-run` shows exactly how
rows are understood. No code changes needed. (The UI wizard in milestone 3 reuses the guesser.)

## Profiles (config/profiles/*.toml)

A profile maps a bank's columns onto one canonical row: account, txn_date, posted_date,
description, signed amount, source_ref, bank_category, mcc. Unmapped columns are preserved
automatically in `extras` (JSON). Columns listed in `drop` are never read or stored.

- **account.source**: `column` (name in a column), `keyed` (last 4 digits of a masked number;
  you name the card once and it's remembered), `constant`, or `prompt` (asked at import).
- **Sign**: with a `[direction]` column, debit = negative, credit = positive. `negative_means`
  cross-checks the amount's own sign against it. Without one, the amount's sign is used.
  Separate `debit_col`/`credit_col` columns are also supported.
- **Dates**: any strptime format; a date can be pulled out of the description by regex with a
  `fallback` to another field.
- Typos in a profile (unknown keys, bad regexes) are rejected with a message naming the file.

## Safety checks (a failed check blocks the import)

Unparseable rows (default: zero tolerated; `--max-error-rate 0.02` relaxes), direction vs.
amount-sign disagreement, implausible dates, empty files, columns the profile expects but the
file lacks. Imports are one database transaction: all or nothing.

## Duplicates

Rows with a bank reference number are identified by it. Otherwise identity is
account + date + description + amount + an occurrence counter, so two identical same-day
purchases both import, while re-importing an overlapping export adds nothing.
Caveat: importing the *same period* from two different formats (e.g. your legacy history and a
fresh bank export) will duplicate rows, because the descriptions differ.

## Merchant normalization (config/normalize.toml)

`KING SOOPERS #9876 COLORADO SPRICO CARD# 1234 09/30/26 ...` -> `KING SOOPERS COLORADO SPRICO`.
Cut markers, processor prefixes and strip patterns are all regexes in that file. The raw
description is always stored untouched; the key can be recomputed after tuning.

## Privacy

Cardholder names are dropped, only the last 4 digits of a card are kept, `data/` and `*.db`
are git-ignored. Don't commit real exports.

## Categorising (milestone 2)

Every import ends by running your rules on the new rows and telling you what's left:

    python -m budgeter rules import config/starter_rules.csv   # transfers, interest, salary, fees (once)
    python -m budgeter import data/export.csv                  # imports, then auto-categorises
    python -m budgeter review                                  # one decision per merchant, not per row
    python -m budgeter txns --unreviewed                       # see what's pending
    python -m budgeter apply [--reapply] [--dry-run]           # re-run rules by hand

**A blank ruleset works.** Everything lands in the review queue; each decision you save as a rule
speeds up the next import. `bootstrap` (below) is an optional shortcut.

### How a row gets its category

`transactions.category_id` is only ever a *confirmed* category. NULL means **Unreviewed**, and a
pending guess lives separately in `suggested_category_id`, so guesses can't hide inside real totals.

1. **Rules** (first winner): priority, then more conditions (amount/MCC/account), then the pattern
   that matches *earliest* in the text (merchant names come first, city tails last), then longer.
2. **Always-review rules** (e.g. Amazon) only *suggest*; you still confirm.
3. **Fuzzy fallback**, deliberately conservative: auto-applies only when a merchant is >= 92% similar to
   one your *rules* already categorise and every near-identical candidate agrees. Merchants with
   mixed history are never used as a reference. Weaker matches (>= 80% / word-set >= 88%) become
   suggestions. Spot-check auto-applied rows with `txns --method fuzzy`.
4. **Manual choices are sticky.** Nothing (including `apply --reapply`) overwrites them.

### Rules

    rules list [--category X]            rules add "KING SOOPERS" --category Groceries
    rules test "AMAZON" --min 14 --max 15    # preview what a rule would match, writes nothing
    rules add "AMAZON.COM" --category Subscriptions --min 14.99 --max 14.99
    rules add "AMAZON.COM" --category Home --always-review
    rules rm|enable|disable ID           rules check   # rules contradicted by your manual overrides
    rules export rules.csv | rules import rules.csv    # editable in a spreadsheet; all-or-nothing

**Hold rules** force manual review: `rules add "INCLEARING CHECK" --hold`. Matches get no category and
no suggestion, fuzzy matching can't touch them, and `review` asks about each row separately (a check
number says nothing about who was paid, so one merchant key covers unrelated payments). Starter rules
include one for checks. In a rules CSV, a blank category means hold.

Conditions: `contains` (default, case/whitespace-insensitive) or `--regex`; `--field description`
to match the raw text; amounts compare the absolute value. `add` warns, and refuses unless
`--force`, if the rule would disagree with rows you already categorised.

### Review queue

`review` groups unresolved rows by merchant. For each: type a category (name, prefix or number),
ENTER accepts the suggestion, `s` skips. It then proposes a rule pattern you can accept, edit, or
decline (`n` = one-off, no rule). A proposal generalises only with evidence: a shorter pattern needs
two or more words, must be shared by two or more real merchant variants, and must not conflict with
history. One example gets the full merchant key. Override individual rows with
`set-category ID... --category X [--save-rule]`; `--clear` sends rows back to the queue.

### Bootstrapping from your old labelled history

    python -m budgeter import data/old-history.csv --account Checking   # legacy-seed profile
    python -m budgeter bootstrap --dry-run                              # preview
    python -m budgeter bootstrap

Maps your old labels through `config/label_map.toml`, gives those rows your own labels, writes rules
for merchants whose labels agree, and *reports* (never guesses) unmapped labels and merchants you
labelled inconsistently, with amount ranges to help you write `--min/--max` rules. Safe to re-run
after you fill in more of the label map.

## Reports (milestone 3a)

    python -m budgeter report summary [--from 2026-01-01 --to 2026-12-31] [--account Checking]
    python -m budgeter report categories --by week|month|quarter|year
    python -m budgeter report flow --by week --ma 2   # income, expenses, net, moving average, savings rate per period
    python -m budgeter report medical          # medical gross, FSA reimbursed, out of pocket
    python -m budgeter report fsa              # use-or-lose status for the current plan year
    python -m budgeter report anomalies [--as-of 2026-10-08]
    python -m budgeter report transfers        # matched pairs and unmatched legs

How totals are counted (the same rules everywhere): periods use the real purchase/effective date;
spending is positive = money out and refunds net against it; income (FSA reimbursements included,
in their own category so they stay separate from salary) is positive = money in; **transfers are excluded from every total**; rows with no category are shown as
**Unreviewed** and never folded into a real category.

### FSA

`FSA Reimbursement` is an ordinary **income** category, kept separate from Salary and Interest so you can see each.
The Overview ledger shows each income category and a total. Medical/Wellbeing still shows what care cost;
`report medical` compares it with the FSA category. The yearly election isn't in bank data, so enter it
once to track use-or-lose:

    python -m budgeter fsa add "2026" --start 2026-01-01 --end 2026-12-31 --election 2500

"Used" means reimbursements *received*, not claims filed, and FSA debit-card purchases never touch the bank
so they are not counted. If more was reimbursed than recorded as medical spending, out of pocket is negative:
the expenses those payouts covered are not in the imported files.

### Dashboard data

The functions behind the dashboard charts live in `budgeter/reports.py`: `flow` (income, expenses, net per
week or month, gaps zero-filled, unreviewed rows included so nothing disappears), `moving_average` (never
reports a partial window), `category_series` (top-N or chosen categories), `movers` (change against the
previous period) and `top_merchants`. They share one x-axis, and `sum(flow net) == summary net` is tested.

### Spending by day (heatmap data)

`report days` lists your highest-spending days and the average per weekday. The dashboard heatmap uses the same
function, `daily_spending`: spending per calendar day (transfers excluded, unreviewed outflows included, refunds
net against their day) shaded into five levels. The default `quantile` method puts the same number of spending days
in each shade so one huge day does not wash out the rest; `linear` scales by the largest day.

### Bank-category suggestions

Credit card exports carry the bank's own category. `config/bank_category_map.toml` maps those labels onto your
categories (edit it freely, then `python -m budgeter bank-map load`). They only ever become **suggestions** in
`review` (press Enter to accept); nothing is applied automatically. A merchant rule always beats a bank label.

### Anomalies and transfers

Three explainable checks (a merchant's charge counts as unusual only if it is well above typical *and* a new high for that merchant; first-ever merchants under $25 are ignored): a category's monthly spend far above its own trailing median; a single charge far
above that merchant's usual; and first-ever merchants (only once there is real history to compare to).
Month-level checks need roughly five months of data, and seasonal bills (annual insurance, holidays) can
trigger them, so treat results as "worth a glance". Transfer pairing matches each Transfer outflow to an equal
inflow in a different account within four days. Unmatched legs are split in two: legs that fall *outside* the other
accounts' date range (a card payment from before your bank export begins) are not errors, while legs *inside* it
usually mean an account you haven't loaded, such as a second card. `report summary` warns when outgoing transfers
have no match, because whatever they paid for is then missing from Spending.

## Try it today (no web interface yet)

The command-line tool is complete; the web interface is not built yet (only a design preview exists).

    python -m budgeter init                                  # create the database and categories
    python -m budgeter rules import config/starter_rules.csv # transfers, salary, interest, fees, FSA, checks
    python -m budgeter import data/your-export.csv --dry-run # preview; then run again without --dry-run
    python -m budgeter review                                # categorise what the rules couldn't
    python -m budgeter report summary                        # totals, with Unreviewed kept separate
    python -m budgeter report flow --by month --ma 3         # income, expenses, net, average, savings rate
    python -m budgeter report days --top 10                  # your highest-spending days and weekdays (the heatmap's data)
    python -m budgeter report anomalies                      # anything unusual (needs ~5 months of data)

Import the starter rules *before* `bootstrap`, so a coarse old "Income" label gets split into Salary and Interest.

## Upgrading

The database migrates itself (up to v5) the first time it's opened. Copy `data/budget.db` first if
you want a safety net.

Insurance is now one category. A database created before this change still has the three old ones;
combine them once:

    python -m budgeter categories rename "Auto Insurance" "Insurance"
    python -m budgeter categories merge "Home Owners Insurance" "Insurance"
    python -m budgeter categories merge "Life Insurance" "Insurance"

Then add the check rule if you imported your rules before this release:

    python -m budgeter rules add "INCLEARING CHECK" --hold

Income is now split into Salary and Interest. On an existing database:

    python -m budgeter categories rename "Income" "Salary"
    python -m budgeter categories add "Interest" --type income
    python -m budgeter rules list --category Salary        # note the id of the INTEREST DEPOSIT rule
    python -m budgeter rules rm <id>
    python -m budgeter rules add "INTEREST DEPOSIT" --category Interest
    python -m budgeter apply --reapply                     # moves rule-made rows; manual choices stay put

FSA (schema v5, applied automatically). A database that already has an FSA category of the short-lived
`reimbursement` type has it converted to `income`. On an older database, create the category *before*
importing the updated starter rules, because a rules import is all-or-nothing:

    python -m budgeter categories add "FSA Reimbursement" --type income
    python -m budgeter rules import config/starter_rules.csv

## Coming next

Milestone 3: Streamlit app (Solarized Dark) with the review queue, mapping wizard, explore and
anomaly views, and transfer pairing.
