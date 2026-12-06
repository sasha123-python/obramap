"""«Mi cuenta» privacy endpoints (RGPD): cookie-consent log, data export, account deletion."""

import ipaddress
import json
import logging
from datetime import datetime, timezone
from typing import Literal
from urllib.parse import parse_qs, unquote

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import CHAT_UPLOAD_DIR, JOB_UPLOAD_DIR, UPLOAD_DIR, settings
from app.core.db import get_db
from app.core.deps import check_reauth, get_current_user, get_optional_user
from app.core.security import (
    ban_email_hash,
    client_ip,
    clear_auth_cookie,
    consent_limiter,
    export_limiter,
    login_limiter,
)
from app.models.contractor_profile import ContractorProfile
from app.models.conversation import Conversation, Message, MessageKind, OfferTemplate, SavedReply
from app.models.job import Job, JobPhoto, JobStatus
from app.models.quote import Quote, QuoteStatus
from app.models.review import Review
from app.models.user import ConsentLog, EmailToken, User
from app.schemas.user import EmailChangeIn, UserOut
from app.services import chat, notifications, verification

router = APIRouter(tags=["account"])
log = logging.getLogger("obramap.account")

CONSENT_COOKIE = "obramap_consent"
OptionalCategory = Literal["preferences", "analytics", "marketing"]


async def is_banned_email(db: AsyncSession, email: str) -> bool:
    """True if this address belonged to a banned account (only its HMAC is kept, see ban_email_hash)."""
    return bool(
        await db.scalar(
            select(User.id).where(User.banned_email_hash == ban_email_hash(email), User.banned_at.is_not(None)).limit(1)
        )
    )


def truncate_ip(host: str | None) -> str | None:
    """IPv4 without the last octet (x.y.z.0), IPv6 cut to /48."""
    try:
        ip = ipaddress.ip_address(host or "")
    except ValueError:
        return None
    net = ipaddress.ip_network(f"{ip}/{24 if ip.version == 4 else 48}", strict=False)
    return str(net.network_address)


async def log_consent(
    db: AsyncSession, request: Request, user_id: int, version: str, categories: list[str], ts: int | None
) -> None:
    """Adds a consent row unless the user's latest one is the same choice (page reloads, re-login). No commit."""
    at = datetime.fromtimestamp(ts, timezone.utc) if ts else datetime.now(timezone.utc)
    cats = sorted(set(categories))
    last = await db.scalar(
        select(ConsentLog).where(ConsentLog.user_id == user_id).order_by(ConsentLog.id.desc()).limit(1)
    )
    if last and last.policy_version == version and sorted(last.categories) == cats and last.consented_at == at:
        return
    db.add(
        ConsentLog(
            user_id=user_id,
            policy_version=version,
            categories=cats,
            consented_at=at,
            user_agent=(request.headers.get("user-agent") or "")[:255] or None,
            ip_truncated=truncate_ip(client_ip(request)),
        )
    )


def consent_from_cookie(request: Request) -> tuple[list[str], int] | None:
    """The banner's cookie (v=…&t=…&c=a.b) for the current policy version, else None."""
    raw = request.cookies.get(CONSENT_COOKIE)
    if not raw:
        return None
    q = parse_qs(unquote(raw))
    if q.get("v", [""])[0] != settings.COOKIE_POLICY_VERSION:
        return None
    try:
        ts = int(q.get("t", ["0"])[0])
    except ValueError:
        return None
    now = int(datetime.now(timezone.utc).timestamp())
    if not 0 < ts <= now + 300:
        return None
    cats = [c for c in q.get("c", [""])[0].split(".") if c in OptionalCategory.__args__]
    return cats, ts


async def log_consent_from_cookie(db: AsyncSession, request: Request, user_id: int) -> None:
    """At login / sign-up: the choice made while anonymous becomes provable for this account. No commit."""
    c = consent_from_cookie(request)
    if c:
        await log_consent(db, request, user_id, settings.COOKIE_POLICY_VERSION, *c)


class ConsentIn(BaseModel):
    version: str = Field(max_length=20)
    categories: list[OptionalCategory] = Field(default_factory=list, max_length=3)
    ts: int | None = Field(default=None, ge=0)


@router.post("/consent", status_code=204, dependencies=[Depends(consent_limiter)])
async def record_consent(
    data: ConsentIn,
    request: Request,
    user: User | None = Depends(get_optional_user),
    db: AsyncSession = Depends(get_db),
):
    """Called by the banner on every choice. Anonymous visitors: nothing is stored (the cookie is the record)."""
    if data.version != settings.COOKIE_POLICY_VERSION:
        raise HTTPException(status.HTTP_409_CONFLICT, "Versión de la política de cookies desactualizada")
    if user:
        now = int(datetime.now(timezone.utc).timestamp())
        ts = data.ts if data.ts and abs(now - data.ts) < 600 else now  # never trust an arbitrary client clock
        await log_consent(db, request, user.id, data.version, list(data.categories), ts)
        await db.commit()
    return Response(status_code=204)


# ── «Descargar mis datos» (RGPD art. 15 + 20) ──
def _iso(d):
    return d.isoformat() if d else None


@router.get("/account/export")
async def export_my_data(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """Only this user's own data. Never: password hash, tokens, internal ids, or other people's
    personal data (chat partners are «Usuario», only own messages are included)."""
    export_limiter.check(f"u{user.id}")
    prof = await db.get(ContractorProfile, user.id)
    jobs = (await db.scalars(select(Job).where(Job.owner_id == user.id).order_by(Job.id))).all()
    my_quotes = (await db.scalars(select(Quote).where(Quote.contractor_id == user.id).order_by(Quote.id))).all()
    received = (
        await db.scalars(
            select(Quote).join(Job, Job.id == Quote.job_id).where(Job.owner_id == user.id).order_by(Quote.id)
        )
    ).all()
    reviews_written = (await db.scalars(select(Review).where(Review.client_id == user.id))).all()
    reviews_received = (await db.scalars(select(Review).where(Review.contractor_id == user.id))).all()
    convs = (
        await db.scalars(
            select(Conversation)
            .where(or_(Conversation.client_id == user.id, Conversation.contractor_id == user.id))
            .order_by(Conversation.id)
        )
    ).all()
    msgs = (await db.scalars(select(Message).where(Message.sender_id == user.id).order_by(Message.id))).all()
    by_conv: dict[int, list] = {}
    for m in msgs:
        by_conv.setdefault(m.conversation_id, []).append(
            {"fecha": _iso(m.created_at), "tipo": m.kind.value, "texto": m.body, "foto": bool(m.photo)}
        )
    replies = (await db.scalars(select(SavedReply).where(SavedReply.user_id == user.id))).all()
    templates = (await db.scalars(select(OfferTemplate).where(OfferTemplate.user_id == user.id))).all()
    consents = (await db.scalars(select(ConsentLog).where(ConsentLog.user_id == user.id).order_by(ConsentLog.id))).all()

    data = {
        "generado": _iso(datetime.now(timezone.utc)),
        "nota": "Copia de tus datos personales en ObraMap (RGPD art. 15 y 20). Los demás usuarios aparecen como "
        "«Usuario» y solo se incluyen tus propios mensajes.",
        "cuenta": {
            "email": user.email,
            "nombre": user.name,
            "telefono": user.phone,
            "tipo": user.role.value,
            "creada": _iso(user.created_at),
            "acceso_con_contraseña": user.password_hash is not None,
            "acceso_con_google": user.google_sub is not None,
            "terminos_version": user.terms_version,
            "terminos_aceptados": _iso(user.terms_accepted_at),
            "novedades": user.newsletter,
            "avisos": {"mensajes": user.notify_messages, "recordatorios": user.notify_reminders},
        },
        "perfil_profesional": prof
        and {
            "titular": prof.headline,
            "descripcion": prof.bio,
            "especialidades": prof.categories,
            "direccion_base": prof.base_address,
            "barrio": prof.district,
            "radio_km": prof.service_radius_km,
            "precio_hora_cents": prof.hourly_rate_cents,
            "años_experiencia": prof.years_experience,
            "fotos": [f"/uploads/{n}" for n in prof.photos],
            "respuesta_automatica": prof.auto_reply,
            "valoracion_media": prof.rating_avg,
            "valoraciones": prof.rating_count,
            "obras_completadas": prof.jobs_completed,
        },
        "obras_publicadas": [
            {
                "titulo": j.title,
                "descripcion": j.description,
                "categoria": j.category.value,
                "presupuesto_cents": j.budget_cents,
                "direccion": j.address,
                "barrio": j.district,
                "telefono_contacto": j.contact_phone,
                "estado": j.status.value,
                "publicada": _iso(j.created_at),
                "terminada": _iso(j.work_done_at),
            }
            for j in jobs
        ],
        "presupuestos_enviados": [
            {
                "obra": q.job.title,
                "precio_cents": q.price_cents,
                "dias": q.days,
                "mensaje": q.message,
                "estado": q.status.value,
                "fecha": _iso(q.created_at),
            }
            for q in my_quotes
        ],
        "presupuestos_recibidos": [
            {
                "obra": q.job.title,
                "profesional": "Usuario",
                "precio_cents": q.price_cents,
                "estado": q.status.value,
                "fecha": _iso(q.created_at),
            }
            for q in received
        ],
        "valoraciones_escritas": [
            {"obra": r.job.title, "puntuacion": r.rating, "comentario": r.comment, "fecha": _iso(r.created_at)}
            for r in reviews_written
        ],
        "valoraciones_recibidas": [
            {"autor": "Usuario", "puntuacion": r.rating, "comentario": r.comment, "fecha": _iso(r.created_at)}
            for r in reviews_received
        ],
        "conversaciones": [
            {
                "obra": c.job.title if c.job else None,
                "con": "Usuario",
                "creada": _iso(c.created_at),
                "mis_mensajes": by_conv.get(c.id, []),
            }
            for c in convs
        ],
        "respuestas_rapidas": [r.text for r in replies],
        "plantillas_de_propuesta": [
            {"titulo": t.title, "precio_cents": t.price_cents, "dias": t.days, "mensaje": t.message} for t in templates
        ],
        "consentimientos_cookies": [
            {
                "version": c.policy_version,
                "categorias": c.categories,
                "fecha": _iso(c.consented_at),
                "navegador": c.user_agent,
                "ip": c.ip_truncated,
            }
            for c in consents
        ],
    }
    return Response(
        json.dumps(data, ensure_ascii=False, indent=2),
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": "attachment; filename=obramap-mis-datos.json", "Cache-Control": "no-store"},
    )


# ── «Cambiar email»: the new address must be confirmed; until then the old one stays ──
@router.post("/account/email", response_model=UserOut, dependencies=[Depends(login_limiter)])
async def change_email(
    data: EmailChangeIn, bg: BackgroundTasks, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    await check_reauth(user, data.password, data.confirm, "CONFIRMAR")
    user = await db.scalar(select(User).where(User.id == user.id).with_for_update())
    if data.email == user.email:
        raise HTTPException(status.HTTP_409_CONFLICT, "Ese ya es tu email")
    if (
        data.email.endswith(".invalid")
        or await db.scalar(select(User.id).where(User.email == data.email))
        or await is_banned_email(db, data.email)
    ):
        raise HTTPException(status.HTTP_409_CONFLICT, "Ya existe una cuenta con este email")
    await verification.check_resend_limit(db, user.id)
    user.pending_email = data.email
    await verification.issue(db, bg, user, verification.CHANGE)
    await db.commit()
    if user.email_verified_at is not None:  # an unverified (maybe mistyped) address gets nothing
        bg.add_task(notifications.email_change_requested, user.email, user.name, data.email, lang=user.lang)
    return UserOut.of(user)


@router.delete("/account/email", response_model=UserOut)
async def cancel_email_change(user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    """The pending address is dropped; links already sent to it stop working (they must match pending_email)."""
    user.pending_email = None
    await db.commit()
    return UserOut.of(user)


# ── «Eliminar mi cuenta» (RGPD art. 17) ──
class DeleteIn(BaseModel):
    password: str | None = Field(default=None, max_length=128)
    confirm: str | None = Field(default=None, max_length=20)  # Google-only accounts type ELIMINAR


def _unlink(folder, names) -> None:
    for n in names:
        if n and "/" not in n and "\\" not in n:
            (folder / n).unlink(missing_ok=True)


def unlink_account_files(files: tuple) -> None:
    """After the commit: profile photos, chat photos and job photos collected by anonymize_account."""
    _unlink(UPLOAD_DIR, files[0])
    _unlink(CHAT_UPLOAD_DIR, files[1])
    if len(files) > 2:
        _unlink(JOB_UPLOAD_DIR, files[2])


async def _delete_own_jobs(db: AsyncSession, uid: int) -> list:
    """Delete all jobs of this user. Returns their photo file names (removed from disk after the commit)."""
    jobs = (await db.scalars(select(Job).where(Job.owner_id == uid))).all()
    if not jobs:
        return []
    job_ids = [j.id for j in jobs]
    files = []
    for ph in (await db.scalars(select(JobPhoto).where(JobPhoto.job_id.in_(job_ids)))).all():
        files.extend([ph.filename, ph.thumb_filename])
    await _merge_job_conversations(db, job_ids)
    await db.flush()
    for j in jobs:
        await db.delete(j)
    return files


async def _merge_job_conversations(db: AsyncSession, job_ids: list[int]) -> None:
    """Deleting jobs sets conversations.job_id = NULL. Merge duplicate (client, contractor) threads
    first, so uq_conversations_pair_job is never violated. Messages move to the thread that is kept."""
    affected = (
        await db.scalars(select(Conversation).where(Conversation.job_id.in_(job_ids)).order_by(Conversation.id))
    ).all()
    by_pair: dict[tuple[int, int], list[Conversation]] = {}
    for c in affected:
        by_pair.setdefault((c.client_id, c.contractor_id), []).append(c)
    for (cid, pid), convs in by_pair.items():
        general = await db.scalar(
            select(Conversation).where(
                Conversation.client_id == cid, Conversation.contractor_id == pid, Conversation.job_id.is_(None)
            )
        )
        # keep the general (no job) thread if there is one, otherwise the oldest job thread
        keep = general or convs[0]
        dups = convs if general else convs[1:]
        for dup in dups:
            await db.execute(update(Message).where(Message.conversation_id == dup.id).values(conversation_id=keep.id))
            await db.delete(dup)


async def anonymize_account(db: AsyncSession, user: User, *, banned: bool = False) -> tuple[list, list, list]:
    """Erase the personal data of a deleted («Eliminar mi cuenta») or banned account; the caller commits,
    then calls unlink_account_files() with the result and closes the user's sockets.
    Deleted: own jobs are deleted. Banned: jobs stay, hidden (every listing filters banned owners), so the
    moderation history still points at them; the address survives only as banned_email_hash (set by the caller)."""
    uid, now = user.id, datetime.now(timezone.utc)
    files_public, files_chat, files_job = [], [], []
    # contractor side: profile + work photos go; quotes keep price/status (other people's deals) without text
    prof = await db.get(ContractorProfile, uid)
    if prof:
        files_public += list(prof.photos or [])
        await db.delete(prof)
    for q in (await db.scalars(select(Quote).where(Quote.contractor_id == uid))).all():
        q.message = ""
        if q.status == QuoteStatus.pending:
            q.status = QuoteStatus.withdrawn
        elif q.status == QuoteStatus.accepted and q.job.status == JobStatus.in_progress:
            q.status = QuoteStatus.withdrawn
            q.job.status = JobStatus.open
    # client side: delete user's jobs (a banned user's jobs are kept hidden)
    if not banned:
        files_job = await _delete_own_jobs(db, uid)
    # chat: own messages lose their content; the other participant keeps the thread
    for m in (await db.scalars(select(Message).where(Message.sender_id == uid))).all():
        files_chat.append(m.photo)
        m.body = "" if m.kind == MessageKind.quote else "Mensaje eliminado"
        m.photo = m.meta = None
    await db.execute(delete(SavedReply).where(SavedReply.user_id == uid))
    await db.execute(delete(OfferTemplate).where(OfferTemplate.user_id == uid))
    await db.execute(update(ConsentLog).where(ConsentLog.user_id == uid).values(user_id=None))
    # the account itself: no email can reach the address again, every session dies (token_version)
    await db.execute(delete(EmailToken).where(EmailToken.user_id == uid))
    user.email = f"{'banned' if banned else 'deleted'}-{uid}@deleted.invalid"  # .invalid: never mailed
    user.pending_email = None
    user.name, user.phone = ("Usuario suspendido" if banned else "Usuario eliminado"), None
    user.password_hash = user.google_sub = None
    user.is_active = False
    if not banned:
        user.deleted_at = now  # a banned account stays visible to admins (journal, unban)
    user.newsletter = user.notify_messages = user.notify_reminders = False
    user.token_version = (user.token_version or 0) + 1
    return files_public, files_chat, files_job


@router.post("/account/delete", status_code=204, dependencies=[Depends(login_limiter)])
async def delete_account(
    data: DeleteIn, response: Response, user: User = Depends(get_current_user), db: AsyncSession = Depends(get_db)
):
    await check_reauth(user, data.password, data.confirm, "ELIMINAR")
    user = await db.scalar(select(User).where(User.id == user.id).with_for_update())
    uid = user.id
    files = await anonymize_account(db, user)
    await db.commit()
    unlink_account_files(files)
    await chat.hub.close_user(uid)
    log.info("Account %s deleted (anonymised)", uid)
    clear_auth_cookie(response)
    response.status_code = 204
    return response
