"""Load db/foods/indian_protein_foods.json into foods. Safe to run again: rows are updated in place.

Usage: DATABASE_URL=postgresql://owner@host/db python db/load_foods.py
Run as the schema owner, after db/migrate.py (needs 0016).
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

import asyncpg

FOODS = Path(__file__).parent / "foods" / "indian_protein_foods.json"
COLUMNS = ("name", "aliases", "source", "source_ref", "category", "kind", "state", "food_groups", "contains",
           "per_100g", "household_units", "recipe_basis", "note")
JSONB = {"per_100g", "household_units", "recipe_basis"}


async def load(dsn: str, path: Path = FOODS) -> int:
    rows = json.loads(path.read_text(encoding="utf-8"))
    if any(r["source"] == "ifct_2017" for r in rows):
        raise ValueError("IFCT 2017 rows need ICMR-NIN's written permission first (spec §4)")
    values = ", ".join(f"${i}::text::jsonb" if c in JSONB else f"${i}" for i, c in enumerate(COLUMNS, 1))
    updates = ", ".join(f"{c} = excluded.{c}" for c in COLUMNS if c not in ("source", "source_ref"))
    sql = (f"INSERT INTO foods ({', '.join(COLUMNS)}) VALUES ({values}) "
           f"ON CONFLICT (source, source_ref) WHERE source_ref IS NOT NULL DO UPDATE SET {updates}")
    conn = await asyncpg.connect(dsn)
    try:
        async with conn.transaction():
            for r in rows:
                await conn.execute(sql, *(json.dumps(r[c]) if c in JSONB else r[c] for c in COLUMNS))
    finally:
        await conn.close()
    return len(rows)


if __name__ == "__main__":
    dsn = os.environ.get("DATABASE_URL")
    if not dsn:
        sys.exit("DATABASE_URL is not set")
    print(f"loaded {asyncio.run(load(dsn))} foods")
