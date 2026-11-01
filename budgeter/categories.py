"""Category management. Everything else references categories by id, so edits are safe."""
from __future__ import annotations

import sqlite3
import tomllib
from pathlib import Path

TYPES = ("spending", "income", "transfer")


class CategoryError(ValueError):
    pass


def seed_if_empty(conn: sqlite3.Connection, seed_path: Path) -> int:
    if conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0]:
        return 0
    items = tomllib.loads(Path(seed_path).read_text(encoding="utf-8")).get("category", [])
    with conn:
        for i, c in enumerate(items):
            conn.execute("INSERT INTO categories(name, type, sort_order) VALUES (?,?,?)",
                         (c["name"], c["type"], (i + 1) * 10))
    return len(items)


def list_categories(conn, include_archived=False):
    q = "SELECT * FROM categories" + ("" if include_archived else " WHERE archived = 0")
    return conn.execute(q + " ORDER BY sort_order, name").fetchall()


def get(conn, name: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM categories WHERE name = ?", (name,)).fetchone()
    if not row:
        raise CategoryError(f"no category named {name!r}")
    return row


def add(conn, name: str, type_: str) -> None:
    if type_ not in TYPES:
        raise CategoryError(f"type must be one of {TYPES}")
    nxt = conn.execute("SELECT COALESCE(MAX(sort_order), 0) + 10 FROM categories").fetchone()[0]
    try:
        with conn:
            conn.execute("INSERT INTO categories(name, type, sort_order) VALUES (?,?,?)", (name, type_, nxt))
    except sqlite3.IntegrityError:
        raise CategoryError(f"category {name!r} already exists") from None


def rename(conn, old: str, new: str) -> None:
    cat = get(conn, old)
    try:
        with conn:
            conn.execute("UPDATE categories SET name = ? WHERE id = ?", (new, cat["id"]))
    except sqlite3.IntegrityError:
        raise CategoryError(f"category {new!r} already exists") from None


def set_type(conn, name: str, type_: str) -> None:
    if type_ not in TYPES:
        raise CategoryError(f"type must be one of {TYPES}")
    with conn:
        conn.execute("UPDATE categories SET type = ? WHERE id = ?", (type_, get(conn, name)["id"]))


def set_archived(conn, name: str, archived: bool) -> None:
    with conn:
        conn.execute("UPDATE categories SET archived = ? WHERE id = ?", (int(archived), get(conn, name)["id"]))


def merge(conn, src: str, dst: str) -> dict:
    """Move everything from src into dst and archive src. Returns counts."""
    a, b = get(conn, src), get(conn, dst)
    if a["id"] == b["id"]:
        raise CategoryError("source and destination are the same category")
    with conn:
        t = conn.execute("UPDATE transactions SET category_id = ? WHERE category_id = ?", (b["id"], a["id"])).rowcount
        r = conn.execute("UPDATE rules SET category_id = ? WHERE category_id = ?", (b["id"], a["id"])).rowcount
        conn.execute("UPDATE categories SET archived = 1 WHERE id = ?", (a["id"],))
    return {"transactions": t, "rules": r, "type_differs": a["type"] != b["type"]}


def search(conn, text: str) -> list[sqlite3.Row]:
    """Find active categories by what a human types: exact name, else prefix, else substring."""
    t = text.strip().casefold()
    active = list_categories(conn)
    for test in (lambda n: n == t, lambda n: n.startswith(t), lambda n: t in n):
        hits = [c for c in active if test(c["name"].casefold())]
        if hits:
            return hits
    return []
