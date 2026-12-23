"""FastAPI entry point: `uvicorn app.main:app`."""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from .api import auth_routes, body_routes, cardio_routes, nutrition_routes, plan_routes, saved_meal_routes, workout_routes
from . import auth, dev
from .api.routes import drain_turns, router
from .auth import AuthDeps, make_sender, pepper_bytes, startup_problems
from .config import DOTENV_KEYS, Settings, settings
from .crypto import FieldCipher
from .db import Database
from .llm.dev_provider import dev_provider
from .llm.gemini_provider import gemini_provider
from .llm.openrouter_provider import openrouter_provider
from .llm.provider import Tier
from .pipeline.orchestrator import Deps
from .status import StatusBus

# At shutdown, in-flight chat turns get this long to finish before they are cancelled (and as long
# again to emit their 'error' status and release the lock).
SHUTDOWN_GRACE_S = 5.0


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
    if kind == "openrouter":                # the same budget shares as Gemini (GEMINI_*_PRIMARY_SHARE)
        return openrouter_provider({Tier.FAST: settings.fast_primary_share,
                                    Tier.REASONING: settings.reasoning_primary_share})
    raise RuntimeError(f"no adapter for IRONPATH_LLM={kind}; implement LLMProvider in app/llm/")


@asynccontextmanager
async def lifespan(app: FastAPI):
    problems = startup_problems(settings, os.environ.get("IRONPATH_LLM", "dev"))
    if problems:
        raise RuntimeError("ironpath will not start: " + "; ".join(problems))
    db = Database(settings.database_url)
    await db.connect()
    redis = Redis.from_url(settings.redis_url)
    configure_logging()
    provider = make_provider()
    # Effective non-secret settings, so a stale shell variable is visible at a glance.
    logging.getLogger("uvicorn.error").info(
        "ironpath: provider=%s s2_timeout=%.1fs s7_timeout=%.1fs primary_share=%.2f/%.2f dotenv_keys_loaded=%d "
        "env=%s dev_auth=%s email=%s",
        os.environ.get("IRONPATH_LLM", "dev"), settings.s2_timeout_s, settings.s7_timeout_s,
        settings.fast_primary_share, settings.reasoning_primary_share, len(DOTENV_KEYS),
        settings.environment, settings.dev_auth, "smtp" if settings.smtp_host else "server log (dev)")
    if getattr(provider, "data_collection", None) == "allow":
        logging.getLogger("uvicorn.error").warning(
            "ironpath: OPENROUTER_DATA_COLLECTION=allow: providers may keep or train on prompts. Made-up test "
            "people only, never real testers' health text")
    for warning in auth.startup_warnings(settings):   # looked up on the module, so a test can replace it
        logging.getLogger("uvicorn.error").warning("ironpath: %s", warning)
    app.state.auth = AuthDeps(settings=settings, pepper=pepper_bytes(settings), mailer=make_sender(settings))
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
    cancelled = await drain_turns(SHUTDOWN_GRACE_S)
    if cancelled:
        logging.getLogger("uvicorn.error").warning(
            "ironpath: cancelled %d chat turn(s) at shutdown; their clients were told to resend", cancelled)
    if hasattr(provider, "aclose"):
        await provider.aclose()
    await db.close()
    await redis.aclose()


def allow_origins(app: FastAPI, s: Settings) -> None:
    """Lets the listed web pages call the API. No credentials: sign-in is a bearer token the page sends itself, never a
    cookie. X-User-Id may be sent only where dev sign-in is on."""
    app.add_middleware(CORSMiddleware, allow_origins=list(s.cors_origins), allow_credentials=False,
                       allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
                       allow_headers=["Authorization", "Content-Type", *(["X-User-Id"] if s.dev_auth else [])], max_age=600)


app = FastAPI(title="Iron Path", version=settings.engine_version, lifespan=lifespan)
allow_origins(app, settings)
app.include_router(router)
app.include_router(auth_routes.router)
app.include_router(plan_routes.router)
app.include_router(cardio_routes.router)     # before the workout routes: /workouts/{id} would take "cardio"
app.include_router(workout_routes.router)
app.include_router(nutrition_routes.router)
app.include_router(saved_meal_routes.router)
app.include_router(body_routes.router)
app.include_router(dev.router)       # a 404 unless dev sign-in is on
