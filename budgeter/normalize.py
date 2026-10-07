"""Turn a noisy bank description into a stable merchant key.

All the patterns live in config/normalize.toml (plus optional per-profile additions),
so tuning the cleanup never requires touching code.
"""
from __future__ import annotations

import re
import tomllib
from pathlib import Path


class Normalizer:
    def __init__(self, cut_markers=(), strip_prefixes=(), strip_patterns=(), dedupe_repeats=True):
        self.spec = dict(cut_markers=list(cut_markers), strip_prefixes=list(strip_prefixes),
                         strip_patterns=list(strip_patterns), dedupe_repeats=dedupe_repeats)
        self._cut = re.compile("|".join(f"(?:{p})" for p in cut_markers), re.I) if cut_markers else None
        self._prefixes = [re.compile(r"^\s*(?:%s)" % p, re.I) for p in strip_prefixes]
        self._patterns = [re.compile(p, re.I) for p in strip_patterns]
        self._dedupe = dedupe_repeats

    @classmethod
    def from_file(cls, path: Path) -> "Normalizer":
        d = tomllib.loads(Path(path).read_text(encoding="utf-8")) if Path(path).exists() else {}
        return cls(d.get("cut_markers", []), d.get("strip_prefixes", []),
                   d.get("strip_patterns", []), d.get("dedupe_repeats", True))

    def extended(self, extra: dict | None) -> "Normalizer":
        """A copy with a profile's [normalize] additions appended to the global lists."""
        if not extra:
            return self
        s = self.spec
        return Normalizer(s["cut_markers"] + list(extra.get("cut_markers", [])),
                          s["strip_prefixes"] + list(extra.get("strip_prefixes", [])),
                          s["strip_patterns"] + list(extra.get("strip_patterns", [])),
                          s["dedupe_repeats"])

    def key(self, text: str) -> str:
        s = re.sub(r"\s+", " ", text.upper()).strip()
        if self._cut:
            m = self._cut.search(s)
            if m and m.start() > 0:
                s = s[: m.start()].strip()
        fallback = s
        for _ in range(3):
            before = s
            for p in self._prefixes:
                stripped = p.sub("", s, count=1).strip()
                if stripped:
                    s = stripped
            if s == before:
                break
        for p in self._patterns:
            s = p.sub(" ", s)
        s = s.replace("*", " ")
        s = re.sub(r"\s+", " ", s)
        s = re.sub(r"^[\W_]+|[\W_]+$", "", s)
        if self._dedupe:
            out: list[str] = []
            for tok in s.split():
                if not out or out[-1] != tok:
                    out.append(tok)
            s = " ".join(out)
        return s or fallback
