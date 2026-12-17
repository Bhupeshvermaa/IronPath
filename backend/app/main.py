"""FastAPI entry point: `uvicorn app.main:app`."""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from redis.asyncio import Redis

from .api.routes import router
from .config import DOTENV_KEYS, settings
from .crypto import FieldCipher
from .db import Database
from .llm.dev_provider import dev_provider
from .llm.gemini_provider import gemini_provider
from .llm.provider import Tier
from .pipeline.orchestrator import Deps
from .status import StatusBus


def configure_logging() -> None:
    """Send the app's own log lines (logger "ironpath") to stderr at IRONPATH_LOG_LEVEL (default INFO),
    in uvicorn's format. Without this only WARNING and above appear, so successful model attempts
    would be invisible."""
    logger = logging.getLogger("ironpath")
    logger.setLevel(os.environ.get("IRONPATH_LOG_LEVEL", "INFO").upper())
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)-9s %(message)s"))
        logger.addHandler(handler)
        logger.propagate = False


def make_provider():
    kind = os.environ.get("IRONPATH_LLM", "dev")
    if kind == "dev":
        return dev_provider()
    if kind == "gemini":
        return gemini_provider({Tier.FAST: settings.fast_primary_share,
                                Tier.REASONING: settings.reasoning_primary_share})
    raise RuntimeError(f"no adapter for IRONPATH_LLM={kind}; implement LLMProvider in app/llm/")


@asynccontextmanager
async def lifespan(app: FastAPI):
    db = Database(settings.database_url)
    await db.connect()
    redis = Redis.from_url(settings.redis_url)
    configure_logging()
    provider = make_provider()
    # Effective non-secret settings, so a stale shell variable is visible at a glance.
    logging.getLogger("uvicorn.error").info(
        "ironpath: provider=%s s2_timeout=%.1fs s7_timeout=%.1fs primary_share=%.2f/%.2f dotenv_keys_loaded=%d",
        os.environ.get("IRONPATH_LLM", "dev"), settings.s2_timeout_s, settings.s7_timeout_s,
        settings.fast_primary_share, settings.reasoning_primary_share, len(DOTENV_KEYS))
    app.state.deps = Deps(
        db=db,
        redis=redis,
        provider=provider,
        status=StatusBus(redis),
        settings=settings,
        cipher=FieldCipher(settings.fernet_key) if settings.fernet_key else None,
        emergency_number=os.environ.get("EMERGENCY_NUMBER", "112"),
    )
    yield
    if hasattr(provider, "aclose"):
        await provider.aclose()
    await db.close()
    await redis.aclose()


app = FastAPI(title="Iron Path", version=settings.engine_version, lifespan=lifespan)
app.include_router(router)
