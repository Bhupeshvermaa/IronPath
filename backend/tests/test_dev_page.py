"""The local chat page (/dev/chat): served only while dev sign-in is on."""
from __future__ import annotations

from types import SimpleNamespace

import httpx
import pytest

from app.config import Settings
from app.main import app


async def _get(dev_auth: bool, path: str = "/dev/chat") -> httpx.Response:
    app.state.deps = SimpleNamespace(settings=Settings(dev_auth=dev_auth))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        return await c.get(path)


async def test_the_page_is_hidden_without_dev_sign_in():
    assert (await _get(False)).status_code == 404


async def test_the_page_may_only_talk_to_this_server():
    r = await _get(True)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/html")
    csp = r.headers["content-security-policy"]
    assert "default-src 'none'" in csp and "connect-src 'self'" in csp and "form-action 'none'" in csp
    assert r.headers["cache-control"] == "no-store"
    assert "/dev/chat" not in (await _get(True, "/openapi.json")).json()["paths"]


@pytest.mark.parametrize("risky", ["innerHTML", "insertAdjacentHTML", "document.write", "localStorage", "sessionStorage",
                                   "document.cookie", "EventSource", "http://", "https://"])
async def test_the_page_keeps_the_token_in_memory_and_shows_text_only(risky):
    r = await _get(True)
    assert r.status_code == 200 and risky not in r.text
