"""Local setup values stay in step across the code, docker-compose.yml and the docs (19 Dec cleanup)."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

from app.config import Settings

ROOT = Path(__file__).resolve().parents[2]


def _compose_postgres_port() -> str:
    m = re.search(r'^\s*ports:\s*\["(\d+):5432"\]', (ROOT / "docker-compose.yml").read_text(), re.M)
    assert m, "docker-compose.yml publishes no Postgres port"
    return m.group(1)


def test_the_local_database_port_matches_compose(monkeypatch):
    port = _compose_postgres_port()
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert f"@localhost:{port}/" in Settings().database_url                        # the code's own default
    assert re.search(rf"^DATABASE_URL=\S+@localhost:{port}/", (ROOT / ".env.example").read_text(), re.M)
    try:
        listed = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    url = re.compile(r"postgres(?:ql)?://[^\s\"'`]*@localhost:(\d+)/")      # host-side Postgres URLs only
    wrong = [(f, m.group(0)) for f in listed.decode().split("\0")
             if f.endswith((".md", ".py", ".sh", ".sql", ".example", ".yml", ".toml")) and (ROOT / f).is_file()
             for m in url.finditer((ROOT / f).read_text(errors="ignore")) if m.group(1) != port]
    assert wrong == []
