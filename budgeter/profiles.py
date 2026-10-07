"""Import profiles: TOML files that describe how to read one bank export format."""
from __future__ import annotations

import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .transforms import FieldSpec, ProfileError

FIELD_NAMES = {"txn_date", "posted_date", "description", "source_ref", "bank_category", "mcc"}
TOP_KEYS = {"name", "version", "family", "detect_headers", "delimiter", "skip_rows", "drop",
            "account", "fields", "amount", "direction", "normalize"}
ACCOUNT_SOURCES = {"column", "keyed", "constant", "prompt"}


@dataclass
class AccountSpec:
    source: str
    col: str | None = None
    name: str | None = None
    key_regex: str | None = None
    kind: str | None = None


@dataclass
class AmountSpec:
    col: str | None = None
    debit_col: str | None = None
    credit_col: str | None = None
    negative_means: str | None = None  # 'debit' | 'credit' | None


@dataclass
class DirectionSpec:
    col: str
    debit: set[str]
    credit: set[str]


@dataclass
class Profile:
    name: str
    version: int
    family: str
    detect_headers: list[str]
    account: AccountSpec
    fields: dict[str, FieldSpec]
    amount: AmountSpec
    direction: DirectionSpec | None = None
    delimiter: str = ","
    skip_rows: int = 0
    drop: list[str] = field(default_factory=list)
    normalize: dict = field(default_factory=dict)
    path: Path | None = None

    def referenced_columns(self) -> list[str]:
        cols: list[str] = []
        for f in self.fields.values():
            cols += f.columns()
        for c in (self.amount.col, self.amount.debit_col, self.amount.credit_col,
                  self.direction.col if self.direction else None, self.account.col):
            if c:
                cols.append(c)
        seen, out = set(), []
        for c in cols:
            if c.casefold() not in seen:
                seen.add(c.casefold())
                out.append(c)
        return out

    def missing_columns(self, headers: list[str]) -> list[str]:
        have = {h.strip().casefold() for h in headers}
        return [c for c in self.referenced_columns() if c.casefold() not in have]


def _allowed(d: dict, allowed: set, where: str):
    bad = set(d) - allowed
    if bad:
        raise ProfileError(f"{where}: unknown keys {sorted(bad)} (allowed: {sorted(allowed)})")


def _build(d: dict, path: Path) -> Profile:
    w = path.name
    _allowed(d, TOP_KEYS, w)
    for k in ("name", "detect_headers", "account", "fields", "amount"):
        if k not in d:
            raise ProfileError(f"{w}: missing required '{k}'")
    if not d["detect_headers"]:
        raise ProfileError(f"{w}: detect_headers must not be empty")

    a = d["account"]
    _allowed(a, {"source", "col", "name", "key_regex", "kind"}, f"{w} [account]")
    if a.get("source") not in ACCOUNT_SOURCES:
        raise ProfileError(f"{w} [account]: source must be one of {sorted(ACCOUNT_SOURCES)}")
    if a["source"] in ("column", "keyed") and not a.get("col"):
        raise ProfileError(f"{w} [account]: source '{a['source']}' needs col")
    if a["source"] == "constant" and not a.get("name"):
        raise ProfileError(f"{w} [account]: source 'constant' needs name")
    if a["source"] == "keyed":
        try:
            if re.compile(a.get("key_regex", "")).groups < 1:
                raise ProfileError(f"{w} [account]: key_regex needs one capture group")
        except re.error as e:
            raise ProfileError(f"{w} [account]: bad key_regex: {e}") from None
    account = AccountSpec(a["source"], a.get("col"), a.get("name"), a.get("key_regex"), a.get("kind"))

    fields = {}
    for fname, fd in d["fields"].items():
        if fname not in FIELD_NAMES:
            raise ProfileError(f"{w}: unknown field '{fname}' (allowed: {sorted(FIELD_NAMES)}). "
                               "Unmapped columns are kept automatically in 'extras'.")
        fields[fname] = FieldSpec.from_dict(fd, f"{w} [fields.{fname}]")
    if "description" not in fields:
        raise ProfileError(f"{w}: fields.description is required")
    if not ({"txn_date", "posted_date"} & set(fields)):
        raise ProfileError(f"{w}: need at least one of fields.txn_date / fields.posted_date")
    for fname, spec in fields.items():
        if spec.fallback and spec.fallback not in fields:
            raise ProfileError(f"{w} [fields.{fname}]: fallback '{spec.fallback}' is not a defined field")
        if fname in ("txn_date", "posted_date") and spec.parse != "date":
            raise ProfileError(f"{w} [fields.{fname}]: dates need parse = \"date\"")

    am = d["amount"]
    _allowed(am, {"col", "debit_col", "credit_col", "negative_means"}, f"{w} [amount]")
    if not (am.get("col") or am.get("debit_col") or am.get("credit_col")):
        raise ProfileError(f"{w} [amount]: need col, or debit_col/credit_col")
    if am.get("col") and (am.get("debit_col") or am.get("credit_col")):
        raise ProfileError(f"{w} [amount]: use col OR debit_col/credit_col, not both")
    if am.get("negative_means") not in (None, "debit", "credit"):
        raise ProfileError(f"{w} [amount]: negative_means must be 'debit' or 'credit'")
    amount = AmountSpec(am.get("col"), am.get("debit_col"), am.get("credit_col"), am.get("negative_means"))

    direction = None
    if "direction" in d:
        dd = d["direction"]
        _allowed(dd, {"col", "debit", "credit"}, f"{w} [direction]")
        if amount.debit_col or amount.credit_col:
            raise ProfileError(f"{w}: [direction] makes no sense with separate debit/credit columns")
        if not dd.get("col") or not dd.get("debit") or not dd.get("credit"):
            raise ProfileError(f"{w} [direction]: needs col, debit, credit")
        direction = DirectionSpec(dd["col"], {x.casefold() for x in dd["debit"]},
                                  {x.casefold() for x in dd["credit"]})

    return Profile(name=d["name"], version=int(d.get("version", 1)), family=d.get("family", d["name"]),
                   detect_headers=list(d["detect_headers"]), account=account, fields=fields,
                   amount=amount, direction=direction, delimiter=d.get("delimiter", ","),
                   skip_rows=int(d.get("skip_rows", 0)), drop=list(d.get("drop", [])),
                   normalize=d.get("normalize", {}), path=path)


def load_profile(path: Path) -> Profile:
    path = Path(path)
    try:
        d = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as e:
        raise ProfileError(f"{path.name}: invalid TOML: {e}") from None
    return _build(d, path)


def load_profiles(directory: Path) -> tuple[list[Profile], list[str]]:
    """Load every *.toml in a directory. Bad files are reported, not fatal."""
    profiles, errors = [], []
    for p in sorted(Path(directory).glob("*.toml")):
        try:
            profiles.append(load_profile(p))
        except ProfileError as e:
            errors.append(str(e))
    return profiles, errors


@dataclass
class Detection:
    profile: Profile | None
    also_matched: list[Profile]
    near_misses: list[tuple[Profile, float]]


def detect(headers: list[str], profiles: list[Profile]) -> Detection:
    """Pick the profile whose detect_headers are all present (most specific wins)."""
    have = {h.strip().casefold() for h in headers}
    scored = []
    for p in profiles:
        want = [h.casefold() for h in p.detect_headers]
        scored.append((sum(w in have for w in want) / len(want), len(want), p))
    full = sorted((s for s in scored if s[0] == 1.0), key=lambda s: (-s[1], s[2].name))
    near = [(p, sc) for sc, _, p in sorted(scored, key=lambda s: -s[0]) if 0.5 <= sc < 1.0][:3]
    return Detection(full[0][2] if full else None, [s[2] for s in full[1:]], near)
