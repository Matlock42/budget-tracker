"""Map a bank's own category labels onto your categories (suggestions only)."""
from __future__ import annotations

import tomllib
from pathlib import Path


def load_toml(conn, path) -> dict:
    """Replace the map from a TOML file ([map] table). Empty values and unknown categories are skipped
    (and reported), never guessed. -> {'loaded': n, 'skipped': [labels]}"""
    p = Path(path)
    if not p.exists():
        return {"loaded": 0, "skipped": []}
    entries = tomllib.loads(p.read_text(encoding="utf-8")).get("map", {})
    active = {r["name"].casefold(): r["id"] for r in conn.execute("SELECT id, name FROM categories WHERE archived = 0")}
    rows, skipped = [], []
    for label, cat in entries.items():
        cid = active.get((cat or "").strip().casefold())
        if cid is None:
            skipped.append(label)
        else:
            rows.append((label.strip(), cid))
    with conn:
        conn.execute("DELETE FROM bank_category_map")
        conn.executemany("INSERT OR REPLACE INTO bank_category_map(bank_category, category_id) VALUES (?,?)", rows)
    return {"loaded": len(rows), "skipped": skipped}


def mapping(conn) -> dict[str, int]:
    """casefolded bank label -> category id (archived categories excluded)."""
    q = ("SELECT m.bank_category, m.category_id FROM bank_category_map m JOIN categories c ON c.id = m.category_id"
         " WHERE c.archived = 0")
    return {r[0].casefold(): r[1] for r in conn.execute(q)}


def rows(conn):
    return conn.execute("SELECT m.bank_category, c.name FROM bank_category_map m JOIN categories c ON c.id = m.category_id"
                        " ORDER BY m.bank_category").fetchall()
