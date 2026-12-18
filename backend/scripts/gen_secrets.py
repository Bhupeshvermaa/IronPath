"""Add FERNET_KEY and AUTH_PEPPER to backend/.env if they are missing. Prints names, never values.

Usage (from backend/):  .venv/bin/python scripts/gen_secrets.py

An existing key is never replaced: data encrypted with FERNET_KEY can only be read with that key,
so rotating it needs a re-encryption job, not this script. Back the .env up somewhere safe; losing
FERNET_KEY means losing every stored symptom and injury description.
"""
from __future__ import annotations

import os
import re
import secrets
import stat
import sys
from pathlib import Path

from cryptography.fernet import Fernet

GENERATORS = {"FERNET_KEY": lambda: Fernet.generate_key().decode(),
              "AUTH_PEPPER": lambda: secrets.token_urlsafe(48)}


def add_missing(env: Path) -> list[str]:
    """Fills an empty `KEY=` line in place (app/config.py keeps the first value it reads, so a second
    line would be ignored) and appends a key that has no line at all. Never touches a set value."""
    text = env.read_text() if env.exists() else ""
    added = []
    for key, make in GENERATORS.items():
        if re.search(rf"(?m)^[ \t]*(?:export[ \t]+)?{key}[ \t]*=[ \t]*\S", text):
            continue
        empty = re.compile(rf"(?m)^[ \t]*(?:export[ \t]+)?{key}[ \t]*=[ \t]*$")
        if empty.search(text):
            text = empty.sub(lambda _: f"{key}={make()}", text, count=1)
        else:
            text += ("" if not text or text.endswith("\n") else "\n") + f"{key}={make()}\n"
        added.append(key)
    if added:
        env.write_text(text)
        os.chmod(env, stat.S_IRUSR | stat.S_IWUSR)
    return added


if __name__ == "__main__":
    path = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parents[1] / ".env"
    added = add_missing(path)
    print(f"added to {path}: {', '.join(added)}" if added else f"{path} already has FERNET_KEY and AUTH_PEPPER")
    if added:
        print("Restart the server. A variable exported in your shell still overrides the file.")
