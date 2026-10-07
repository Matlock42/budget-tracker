"""A small, fixed vocabulary of field transforms.

Profiles (TOML) combine these building blocks; they cannot run arbitrary code,
which keeps them easy to audit.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal


class ProfileError(ValueError):
    """A profile file is invalid."""


class TransformError(ValueError):
    """A single cell could not be parsed."""


# ---------------------------------------------------------------- primitives

_NUM_RE = re.compile(r"^(?:\d+(?:\.\d*)?|\.\d+)$")


def parse_money(text: str) -> int:
    """'$1,234.50' -> 123450.  '($5.00)', '-$5.00', '5.00-' -> -500 (sign as written)."""
    s = str(text).strip()
    if not s:
        raise TransformError("empty amount")
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg, s = True, s[1:-1].strip()
    if s.endswith("-"):
        neg, s = True, s[:-1].strip()
    s = re.sub(r"[$€£\s,]", "", s)
    if s.startswith("-"):
        neg, s = True, s[1:]
    elif s.startswith("+"):
        s = s[1:]
    if not _NUM_RE.match(s):
        raise TransformError(f"not a money value: {text!r}")
    cents = int((Decimal(s) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return -cents if neg else cents


def parse_date(text: str, fmts: list[str]) -> str:
    """Parse with the first matching strptime format; return ISO 'YYYY-MM-DD'."""
    t = text.strip()
    for f in fmts:
        try:
            return datetime.strptime(t, f).date().isoformat()
        except ValueError:
            continue
    raise TransformError(f"date {text!r} does not match {fmts}")


CLEAN = {
    "strip": lambda s: s.strip(),
    "collapse_ws": lambda s: re.sub(r"\s+", " ", s).strip(),
    "upper": lambda s: s.upper(),
    "lower": lambda s: s.lower(),
}


def cell(row: dict, col: str) -> str:
    """Case-insensitive column lookup on a row whose keys are casefolded."""
    return row.get(col.casefold(), "")


# ---------------------------------------------------------------- field spec

_ALLOWED = {"col", "cols", "join", "const", "extract", "clean", "parse", "fmt", "fmts", "fallback"}


@dataclass
class FieldSpec:
    col: str | None = None
    cols: list[str] = field(default_factory=list)
    join: str = " "
    const: str | None = None
    extract: list[str] = field(default_factory=list)
    clean: list[str] = field(default_factory=list)
    parse: str = "text"
    fmts: list[str] = field(default_factory=list)
    fallback: str | None = None
    _rx: list = field(default_factory=list, init=False, repr=False)

    @classmethod
    def from_dict(cls, d: dict, where: str) -> "FieldSpec":
        bad = set(d) - _ALLOWED
        if bad:
            raise ProfileError(f"{where}: unknown keys {sorted(bad)} (allowed: {sorted(_ALLOWED)})")
        if sum(k in d for k in ("col", "cols", "const")) != 1:
            raise ProfileError(f"{where}: give exactly one of col / cols / const")
        extract = d.get("extract", [])
        extract = [extract] if isinstance(extract, str) else list(extract)
        clean = d.get("clean", [])
        clean = [clean] if isinstance(clean, str) else list(clean)
        for c in clean:
            if c not in CLEAN:
                raise ProfileError(f"{where}: unknown clean step {c!r} (allowed: {sorted(CLEAN)})")
        fmts = list(d.get("fmts", []))
        if "fmt" in d:
            fmts.insert(0, d["fmt"])
        parse = d.get("parse", "text")
        if parse not in ("text", "date"):
            raise ProfileError(f"{where}: parse must be 'text' or 'date'")
        if parse == "date" and not fmts:
            raise ProfileError(f"{where}: date fields need fmt or fmts")
        spec = cls(d.get("col"), list(d.get("cols", [])), d.get("join", " "), d.get("const"),
                   extract, clean, parse, fmts, d.get("fallback"))
        try:
            spec._rx = [re.compile(p, re.IGNORECASE) for p in extract]
        except re.error as e:
            raise ProfileError(f"{where}: bad regex in extract: {e}") from None
        return spec

    def columns(self) -> list[str]:
        return ([self.col] if self.col else []) + self.cols

    def evaluate(self, row: dict) -> str | None:
        """Return the cleaned/parsed value, or None when empty or the pattern didn't match."""
        if self.const is not None:
            raw = self.const
        elif self.cols:
            raw = self.join.join(p for p in (cell(row, c).strip() for c in self.cols) if p)
        else:
            raw = cell(row, self.col)
        raw = raw.strip()
        if self._rx:
            for rx in self._rx:
                m = rx.search(raw)
                if m:
                    raw = (m.group(1) or "") if rx.groups else m.group(0)
                    break
            else:
                raw = ""
        for step in self.clean:
            raw = CLEAN[step](raw)
        if not raw:
            return None
        if self.parse == "date":
            return parse_date(raw, self.fmts)
        return raw
