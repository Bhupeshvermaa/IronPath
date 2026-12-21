"""The local chat page: a test bench for the API, not the client app. A 404 unless dev sign-in is on
(IRONPATH_DEV_AUTH=1, which production refuses to start with)."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import HTMLResponse

router = APIRouter(include_in_schema=False)
PAGE = Path(__file__).with_name("chat.html")
HEADERS = {
    "Cache-Control": "no-store",
    # The page's own inline script and style, and requests to this server only.
    "Content-Security-Policy": ("default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                                "connect-src 'self'; form-action 'none'; base-uri 'none'; frame-ancestors 'none'"),
}


@router.get("/dev/chat")
async def chat_page(request: Request) -> HTMLResponse:
    if not request.app.state.deps.settings.dev_auth:
        raise HTTPException(404)
    return HTMLResponse(PAGE.read_text(encoding="utf-8"), headers=HEADERS)
