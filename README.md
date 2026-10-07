# budgeter - local budget importer (milestone 1: foundation)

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

## Coming next

Milestone 2: rules engine (contains/regex, amount range, MCC, priority, "always review"),
fuzzy fallback, review queue logic, optional bootstrap from your labelled history.
Milestone 3: Streamlit app (Solarized Dark), mapping wizard, explore + anomalies, transfer pairing.
