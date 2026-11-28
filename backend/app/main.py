"""FastAPI app: CORS, routers, static frontend, lifespan."""
import logging
import asyncio
from contextlib import asynccontextmanager, suppress

import stripe

from fastapi import APIRouter, Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.middleware.sessions import SessionMiddleware

from app.core import db as dbmod
from app.core.config import FRONTEND_DIR, UPLOAD_DIR, settings
from app.core.db import get_db
from app.services import chat
from app.api import auth, chat_tools, contractors, conversations, google, jobs, payments, quotes, reviews, stripe_webhook


@asynccontextmanager
async def lifespan(app: FastAPI):
    reminders = asyncio.create_task(chat.reminder_loop()) if settings.RUN_REMINDERS else None
    yield
    if reminders:
        reminders.cancel()
        with suppress(asyncio.CancelledError):
            await reminders
    await dbmod.engine.dispose()


app = FastAPI(
    title="ObraMap API",
    version="2.0.0",
    lifespan=lifespan,
    docs_url="/api/docs" if settings.DEBUG else None,
    openapi_url="/api/openapi.json" if settings.DEBUG else None,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type"],
)

# Short-lived signed session, only for the OAuth state/nonce during the Google redirect
app.add_middleware(SessionMiddleware, secret_key=settings.JWT_SECRET, session_cookie="obramap_oauth",
                   max_age=600, same_site="lax", https_only=settings.COOKIE_SECURE)

@app.exception_handler(stripe.StripeError)
async def stripe_error(request, exc: stripe.StripeError):
    logging.getLogger("obramap.stripe").warning("Stripe error: %s", exc.user_message or exc)
    return JSONResponse({"detail": "Stripe no pudo procesar la operación. Inténtalo de nuevo."}, status_code=502)


api = APIRouter(prefix="/api")


@api.get("/health", tags=["meta"])
async def health(db: AsyncSession = Depends(get_db)):
    try:
        postgis = (await db.execute(text("SELECT postgis_version()"))).scalar_one()
    except Exception:  # DB down or PostGIS missing
        return JSONResponse({"status": "degraded", "db": "error"}, status_code=503)
    return {"status": "ok", "db": "ok", "postgis": postgis}


for r in (auth.router, google.router, jobs.router, jobs.geo_router, contractors.router, quotes.router,
          payments.router, stripe_webhook.router, reviews.router, conversations.router, conversations.ws_router,
          chat_tools.router):
    api.include_router(r)
app.include_router(api)

UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=FRONTEND_DIR, html=True), name="frontend")
