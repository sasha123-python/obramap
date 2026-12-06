"""admin.html — Denuncias y sanciones (ADMIN_EMAILS with a confirmed address; every endpoint checks it: 401 / 403).
Reports queue, user search & filters (warned / banned), read-only chat inspection (journaled), warnings (1 & 2 →
email + site banner; 3rd → automatic permanent ban), remove warning, direct ban / unban (with re-auth confirmation).
All actions are recorded in the append-only admin_actions journal (protected by DB trigger)."""

from collections import Counter
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.account import anonymize_account, unlink_account_files
from app.api.conversations import _MEDIA
from app.api.jobs import _photo_out, remove_photo_files
from app.core.config import CHAT_UPLOAD_DIR
from app.core.db import get_db
from app.core.deps import check_reauth, require_admin
from app.core.security import admin_limiter, ban_email_hash
from app.models.conversation import Conversation, Message, MessageKind
from app.models.job import Job, JobPhoto
from app.models.moderation import REPORT_REASONS, AdminAction, Report, UserWarning
from app.models.stats import DailyStat
from app.models.user import User
from app.schemas.admin import (
    AdminStats,
    BanIn,
    ChatMessage,
    DailyStatPoint,
    DismissIn,
    JournalItem,
    Party,
    PlatformStatsOut,
    ReportDetail,
    ReportList,
    ReportRow,
    RevokeWarningIn,
    StatsTotals,
    TopCountItem,
    UnbanIn,
    UserDetail,
    UserRow,
    WarnIn,
    WarningOut,
)
from app.services import chat, notifications

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])

MAX_WARNINGS = 3


def _party(u: User) -> Party:
    return Party(
        id=u.id,
        name=u.name,
        email=u.email,
        role=u.role.value,
        warnings_count=u.warnings_count or 0,
        banned_at=u.banned_at,
        ban_reason=u.ban_reason,
    )


def _warning_out(w: UserWarning) -> WarningOut:
    return WarningOut(
        id=w.id,
        user_id=w.user_id,
        reason=w.reason,
        reason_label=REPORT_REASONS.get(w.reason, w.reason),
        comment=w.comment,
        admin_email=w.admin.email if w.admin else "",
        report_id=w.report_id,
        created_at=w.created_at,
        revoked_at=w.revoked_at,
        revoke_comment=w.revoke_comment,
    )


def _report_row(r: Report) -> ReportRow:
    return ReportRow(
        id=r.id,
        target_type=r.target_type,
        conversation_id=r.conversation_id,
        job_id=r.job_id,
        job_title=r.job.title if r.job else None,
        reason=r.reason,
        reason_label=REPORT_REASONS.get(r.reason, r.reason),
        comment=r.comment,
        status=r.status,
        reporter=_party(r.reporter),
        reported_user=_party(r.reported_user),
        created_at=r.created_at,
        resolved_at=r.resolved_at,
    )


def _journal_out(a: AdminAction, emails: dict[int, str] | None = None) -> JournalItem:
    return JournalItem(
        id=a.id,
        at=a.created_at,
        admin_email=a.admin_email,
        action=a.action,
        target_user_id=a.target_user_id,
        target_user_email=(emails or {}).get(a.target_user_id) if a.target_user_id else None,
        report_id=a.report_id,
        reason=a.reason,
        comment=a.comment,
    )


async def _stats(db: AsyncSession) -> AdminStats:
    open_r = await db.scalar(select(func.count(Report.id)).where(Report.status == "open")) or 0
    warned = (
        await db.scalar(
            select(func.count(User.id)).where(
                User.warnings_count > 0, User.banned_at.is_(None), User.deleted_at.is_(None)
            )
        )
        or 0
    )
    banned = (
        await db.scalar(select(func.count(User.id)).where(User.banned_at.is_not(None), User.deleted_at.is_(None))) or 0
    )
    return AdminStats(open_reports=open_r, warned_users=warned, banned_users=banned)


async def _ban(db: AsyncSession, u: User, now: datetime, reason: str) -> tuple[list, list]:
    """Permanent ban: flag + reason, every session revoked, personal data anonymised like «Eliminar mi cuenta»
    (jobs kept hidden); only the e-mail's HMAC stays, to refuse the same address again. Caller commits, then
    unlink_account_files(result)."""
    u.banned_at, u.ban_reason = now, reason
    u.banned_email_hash = ban_email_hash(u.email)
    return await anonymize_account(db, u, banned=True)  # also bumps token_version: every session dies


async def _recount_warnings(db: AsyncSession, user: User) -> int:
    cnt = (
        await db.scalar(
            select(func.count(UserWarning.id)).where(UserWarning.user_id == user.id, UserWarning.revoked_at.is_(None))
        )
        or 0
    )
    user.warnings_count = cnt
    return cnt


async def _report_conversation(db: AsyncSession, r: Report) -> Conversation | None:
    if r.conversation_id:
        return await db.get(Conversation, r.conversation_id)
    # fallback: find a conversation between reporter and reported_user (for the job if present, else latest)
    pair = or_(
        (Conversation.client_id == r.reporter_id) & (Conversation.contractor_id == r.reported_user_id),
        (Conversation.client_id == r.reported_user_id) & (Conversation.contractor_id == r.reporter_id),
    )
    stmt = select(Conversation).where(pair)
    if r.job_id:
        c = await db.scalar(stmt.where(Conversation.job_id == r.job_id).limit(1))
        if c:
            return c
    return await db.scalar(stmt.order_by(Conversation.last_message_at.desc()).limit(1))


async def _user_emails(db: AsyncSession, actions: list[AdminAction]) -> dict[int, str]:
    ids = {a.target_user_id for a in actions if a.target_user_id}
    if not ids:
        return {}
    rows = await db.execute(select(User.id, User.email).where(User.id.in_(ids)))
    return dict(rows.all())


async def _build_user_detail(db: AsyncSession, u: User, admin: User) -> UserDetail:
    warnings = (
        await db.scalars(select(UserWarning).where(UserWarning.user_id == u.id).order_by(UserWarning.id.desc()))
    ).all()
    reports = (
        await db.scalars(select(Report).where(Report.reported_user_id == u.id).order_by(Report.id.desc()).limit(100))
    ).all()
    actions = (
        await db.scalars(
            select(AdminAction).where(AdminAction.target_user_id == u.id).order_by(AdminAction.id.desc()).limit(100)
        )
    ).all()
    open_cnt = sum(1 for r in reports if r.status == "open")
    row = UserRow(
        id=u.id,
        name=u.name,
        email=u.email,
        role=u.role.value,
        email_verified=u.email_verified,
        warnings_count=u.warnings_count or 0,
        banned_at=u.banned_at,
        ban_reason=u.ban_reason,
        created_at=u.created_at,
        open_reports_count=open_cnt,
    )
    return UserDetail(
        user=row,
        warnings=[_warning_out(w) for w in warnings],
        reports=[_report_row(r) for r in reports],
        journal=[_journal_out(a, {u.id: u.email}) for a in actions],
        needs_password=admin.password_hash is not None,
    )


async def _build_report_detail(db: AsyncSession, r: Report, admin: User) -> ReportDetail:
    warnings = (
        await db.scalars(
            select(UserWarning).where(UserWarning.user_id == r.reported_user_id).order_by(UserWarning.id.desc())
        )
    ).all()
    actions = (
        await db.scalars(
            select(AdminAction)
            .where(or_(AdminAction.report_id == r.id, AdminAction.target_user_id == r.reported_user_id))
            .order_by(AdminAction.id.desc())
            .limit(100)
        )
    ).all()
    emails = await _user_emails(db, actions)
    conv = await _report_conversation(db, r)
    job_photos = []
    if r.job_id:
        phs = (
            await db.scalars(
                select(JobPhoto).where(JobPhoto.job_id == r.job_id).order_by(JobPhoto.position, JobPhoto.id)
            )
        ).all()
        job_photos = [_photo_out(p) for p in phs]
    return ReportDetail(
        row=_report_row(r),
        warnings=[_warning_out(w) for w in warnings],
        has_chat=conv is not None,
        journal=[_journal_out(a, emails) for a in actions],
        needs_password=admin.password_hash is not None,
        job_photos=job_photos,
    )


# ── summary / badge ──
@router.get("/summary")
async def summary(db: AsyncSession = Depends(get_db)):
    """Counter for the «Admin» link (loaded once per page, not per click)."""
    open_r = await db.scalar(select(func.count(Report.id)).where(Report.status == "open")) or 0
    return {"open": open_r}


# ── reports queue ──
@router.get("/reports", response_model=ReportList)
async def list_reports(
    filter: str = Query("open", pattern="^(open|resolved|dismissed|all)$"),
    q: str = Query("", max_length=100),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(Report).order_by(Report.id.desc()).limit(500)
    if filter != "all":
        stmt = stmt.where(Report.status == filter)
    rows = [_report_row(r) for r in (await db.scalars(stmt)).all()]
    if needle := q.strip().lower():
        rows = [
            r
            for r in rows
            if needle
            in " ".join(
                (
                    str(r.id),
                    r.reason_label,
                    r.comment,
                    r.job_title or "",
                    r.reporter.name,
                    r.reporter.email,
                    r.reported_user.name,
                    r.reported_user.email,
                )
            ).lower()
        ]
    return ReportList(stats=await _stats(db), items=rows)


@router.get("/reports/{report_id}", response_model=ReportDetail)
async def report_detail(report_id: int, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    r = await db.get(Report, report_id)
    if not r:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Denuncia no encontrada")
    return await _build_report_detail(db, r, admin)


@router.post("/reports/{report_id}/dismiss", response_model=ReportDetail, dependencies=[Depends(admin_limiter)])
async def dismiss_report(
    report_id: int, data: DismissIn, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)
):
    r = await db.scalar(select(Report).where(Report.id == report_id).with_for_update(of=Report))
    if not r:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Denuncia no encontrada")
    if r.status != "open":
        raise HTTPException(status.HTTP_409_CONFLICT, "Esta denuncia ya está cerrada")
    r.status = "dismissed"
    r.resolved_at = datetime.now(timezone.utc)
    r.resolved_by = admin.id
    db.add(
        AdminAction(
            admin_id=admin.id,
            admin_email=admin.email,
            action="dismiss_report",
            target_user_id=r.reported_user_id,
            report_id=r.id,
            comment=data.comment,
        )
    )
    await db.commit()
    await db.refresh(r)
    return await _build_report_detail(db, r, admin)


# ── chat inspection (read-only; every view is journaled) ──
@router.get("/reports/{report_id}/messages", response_model=list[ChatMessage])
async def report_chat(report_id: int, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    r = await db.get(Report, report_id)
    if not r:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Denuncia no encontrada")
    db.add(
        AdminAction(
            admin_id=admin.id,
            admin_email=admin.email,
            action="view_chat",
            target_user_id=r.reported_user_id,
            report_id=r.id,
        )
    )
    await db.commit()
    c = await _report_conversation(db, r)
    if not c:
        return []
    names = {c.client_id: c.client.name, c.contractor_id: c.contractor.name}
    out = []
    for m in await db.scalars(select(Message).where(Message.conversation_id == c.id).order_by(Message.id).limit(2000)):
        side = "system" if m.sender_id is None else ("client" if m.sender_id == c.client_id else "contractor")
        out.append(
            ChatMessage(
                id=m.id,
                at=m.created_at,
                side=side,
                sender=names.get(m.sender_id, "ObraMap"),
                kind=m.kind.value,
                body=m.body,
                price_cents=m.quote.price_cents if m.kind == MessageKind.quote and m.quote else None,
                photo_url=f"/api/admin/reports/{r.id}/photos/{m.id}" if m.photo else None,
            )
        )
    return out


@router.get("/reports/{report_id}/photos/{message_id}", include_in_schema=False)
async def report_photo(report_id: int, message_id: int, db: AsyncSession = Depends(get_db)):
    r = await db.get(Report, report_id)
    if not r:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Denuncia no encontrada")
    c = await _report_conversation(db, r)
    m = await db.get(Message, message_id)
    if not c or not m or m.conversation_id != c.id or not m.photo:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Foto no encontrada")
    path = CHAT_UPLOAD_DIR / m.photo
    if "/" in m.photo or "\\" in m.photo or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Foto no encontrada")
    return FileResponse(
        path,
        media_type=_MEDIA.get(path.suffix.lower(), "application/octet-stream"),
        headers={"Cache-Control": "private, no-store"},
    )


# ── users search & sanctions ──
@router.get("/users", response_model=list[UserRow])
async def list_users(
    filter: str = Query("all", pattern="^(all|warned|banned)$"),
    q: str = Query("", max_length=100),
    db: AsyncSession = Depends(get_db),
):
    stmt = select(User).where(User.deleted_at.is_(None)).order_by(User.id.desc()).limit(200)
    if filter == "warned":
        stmt = stmt.where(User.warnings_count > 0, User.banned_at.is_(None))
    elif filter == "banned":
        stmt = stmt.where(User.banned_at.is_not(None))
    if needle := q.strip():
        term = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        like = f"%{term}%"
        cond = User.name.ilike(like, escape="\\") | User.email.ilike(like, escape="\\")
        if "@" in needle:  # a banned account keeps only the HMAC: an exact address still finds it
            cond = cond | (User.banned_email_hash == ban_email_hash(needle))
        stmt = stmt.where(cond)
    users = (await db.scalars(stmt)).all()
    if not users:
        return []
    uids = [u.id for u in users]
    open_counts = dict(
        (
            await db.execute(
                select(Report.reported_user_id, func.count(Report.id))
                .where(Report.reported_user_id.in_(uids), Report.status == "open")
                .group_by(Report.reported_user_id)
            )
        ).all()
    )
    return [
        UserRow(
            id=u.id,
            name=u.name,
            email=u.email,
            role=u.role.value,
            email_verified=u.email_verified,
            warnings_count=u.warnings_count or 0,
            banned_at=u.banned_at,
            ban_reason=u.ban_reason,
            created_at=u.created_at,
            open_reports_count=open_counts.get(u.id, 0),
        )
        for u in users
    ]


@router.get("/users/{user_id}", response_model=UserDetail)
async def user_detail(user_id: int, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)):
    u = await db.get(User, user_id)
    if not u or u.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Usuario no encontrado")
    return await _build_user_detail(db, u, admin)


@router.post("/users/{user_id}/warn", response_model=UserDetail, dependencies=[Depends(admin_limiter)])
async def warn_user(
    user_id: int,
    data: WarnIn,
    bg: BackgroundTasks,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Issue a formal warning. 1st & 2nd → email + site banner; 3rd → automatic permanent ban."""
    if user_id == admin.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No puedes advertirte ni banearte a ti mismo")
    u = await db.scalar(select(User).where(User.id == user_id).with_for_update())
    if not u or u.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Usuario no encontrado")
    if u.banned_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Este usuario ya está baneado")

    now = datetime.now(timezone.utc)
    w = UserWarning(user_id=u.id, admin_id=admin.id, report_id=data.report_id, reason=data.reason, comment=data.comment)
    db.add(w)
    await db.flush()
    cnt = await _recount_warnings(db, u)
    reason_label = REPORT_REASONS.get(data.reason, data.reason)
    db.add(
        AdminAction(
            admin_id=admin.id,
            admin_email=admin.email,
            action="warn",
            target_user_id=u.id,
            report_id=data.report_id,
            reason=data.reason,
            comment=data.comment,
        )
    )
    if data.report_id:
        rep = await db.get(Report, data.report_id)
        if rep and rep.status == "open":
            rep.status, rep.resolved_at, rep.resolved_by = "resolved", now, admin.id

    auto_banned = cnt >= MAX_WARNINGS
    if auto_banned:
        mail = (u.email, u.name, u.lang)  # the last mail goes to the real address, before it is anonymised
        files = await _ban(db, u, now, f"3 advertencias acumuladas ({reason_label}: {data.comment})")
        db.add(
            AdminAction(
                admin_id=admin.id,
                admin_email=admin.email,
                action="ban",
                target_user_id=u.id,
                report_id=data.report_id,
                reason=data.reason,
                comment=f"Baneo automático tras 3 advertencias. {data.comment}",
            )
        )
    await db.commit()
    if auto_banned:
        unlink_account_files(files)
        await chat.hub.close_user(u.id)
        bg.add_task(notifications.user_banned, mail[0], mail[1], data.reason, data.comment, lang=mail[2])
    else:
        bg.add_task(notifications.user_warning, u.email, u.name, cnt, data.reason, data.comment, lang=u.lang)
    await db.refresh(u)
    return await _build_user_detail(db, u, admin)


@router.post("/warnings/{warning_id}/revoke", response_model=UserDetail, dependencies=[Depends(admin_limiter)])
async def revoke_warning(
    warning_id: int, data: RevokeWarningIn, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)
):
    """Remove an active warning (if issued by mistake). Does not automatically unban a banned user."""
    w = await db.scalar(select(UserWarning).where(UserWarning.id == warning_id).with_for_update(of=UserWarning))
    if not w:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Advertencia no encontrada")
    if w.revoked_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Esta advertencia ya fue retirada")
    u = await db.scalar(select(User).where(User.id == w.user_id).with_for_update())
    w.revoked_at = datetime.now(timezone.utc)
    w.revoked_by = admin.id
    w.revoke_comment = data.comment
    await db.flush()
    await _recount_warnings(db, u)
    db.add(
        AdminAction(
            admin_id=admin.id,
            admin_email=admin.email,
            action="unwarn",
            target_user_id=u.id,
            report_id=w.report_id,
            reason=w.reason,
            comment=data.comment,
        )
    )
    await db.commit()
    await db.refresh(u)
    return await _build_user_detail(db, u, admin)


@router.post("/users/{user_id}/ban", response_model=UserDetail, dependencies=[Depends(admin_limiter)])
async def ban_user(
    user_id: int,
    data: BanIn,
    bg: BackgroundTasks,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Immediate permanent ban (requires re-auth confirmation). Revokes all HTTP & WS sessions."""
    if user_id == admin.id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No puedes banearte a ti mismo")
    await check_reauth(admin, data.password, data.confirm, "CONFIRMAR")
    u = await db.scalar(select(User).where(User.id == user_id).with_for_update())
    if not u or u.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Usuario no encontrado")
    if u.banned_at is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Este usuario ya está baneado")

    now = datetime.now(timezone.utc)
    reason_label = REPORT_REASONS.get(data.reason, data.reason)
    mail = (u.email, u.name, u.lang)  # the ban mail goes to the real address, before it is anonymised
    files = await _ban(db, u, now, f"{reason_label}: {data.comment}")
    db.add(
        AdminAction(
            admin_id=admin.id,
            admin_email=admin.email,
            action="ban",
            target_user_id=u.id,
            report_id=data.report_id,
            reason=data.reason,
            comment=data.comment,
        )
    )
    if data.report_id:
        rep = await db.get(Report, data.report_id)
        if rep and rep.status == "open":
            rep.status, rep.resolved_at, rep.resolved_by = "resolved", now, admin.id
    await db.commit()
    unlink_account_files(files)
    await chat.hub.close_user(u.id)
    bg.add_task(notifications.user_banned, mail[0], mail[1], data.reason, data.comment, lang=mail[2])
    await db.refresh(u)
    return await _build_user_detail(db, u, admin)


@router.post("/users/{user_id}/unban", response_model=UserDetail, dependencies=[Depends(admin_limiter)])
async def unban_user(
    user_id: int,
    data: UnbanIn,
    bg: BackgroundTasks,
    admin: User = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Lift a permanent ban (requires re-auth confirmation). The banned account was anonymised, so it cannot
    come back: lifting the ban drops the e-mail hash and the person may sign up again with that address."""
    await check_reauth(admin, data.password, data.confirm, "CONFIRMAR")
    u = await db.scalar(select(User).where(User.id == user_id).with_for_update())
    if not u or u.deleted_at is not None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Usuario no encontrado")
    if u.banned_at is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Este usuario no está baneado")

    u.banned_at = None
    u.ban_reason = None
    u.banned_email_hash = None
    db.add(
        AdminAction(
            admin_id=admin.id, admin_email=admin.email, action="unban", target_user_id=u.id, comment=data.comment
        )
    )
    await db.commit()
    bg.add_task(notifications.user_unbanned, u.email, u.name, lang=u.lang)  # skipped for an anonymised .invalid
    await db.refresh(u)
    return await _build_user_detail(db, u, admin)


# ── job photos moderation ──
@router.delete("/job-photos/{photo_id}", status_code=204, dependencies=[Depends(admin_limiter)])
async def delete_job_photo_admin(
    photo_id: int, admin: User = Depends(require_admin), db: AsyncSession = Depends(get_db)
):
    """Admin can delete any job photo; recorded in the append-only journal."""
    ph = await db.get(JobPhoto, photo_id)
    if not ph:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Foto no encontrada")
    job = await db.get(Job, ph.job_id)
    target_uid = job.owner_id if job else None
    db.add(
        AdminAction(
            admin_id=admin.id,
            admin_email=admin.email,
            action="delete_photo",
            target_user_id=target_uid,
            comment=f"Foto #{ph.id} eliminada de obra #{ph.job_id}",
        )
    )
    await db.delete(ph)
    await db.commit()
    remove_photo_files(ph)


# ── pre-aggregated daily statistics (computed once a day by worker, never on-the-fly) ──
@router.get("/stats", response_model=PlatformStatsOut)
async def platform_stats(days: int = Query(30, ge=7, le=90), db: AsyncSession = Depends(get_db)):
    """Read pre-aggregated rows from daily_stats for 7, 30, or 90 days."""
    days = 7 if days <= 7 else (30 if days <= 30 else 90)
    today = datetime.now(timezone.utc).date()
    start_day = today - timedelta(days=days - 1)
    rows = (
        await db.scalars(
            select(DailyStat).where(DailyStat.day >= start_day, DailyStat.day <= today).order_by(DailyStat.day)
        )
    ).all()
    by_day = {r.day: r for r in rows}

    series: list[DailyStatPoint] = []
    tot_cli = tot_pro = tot_jobs = tot_chats = tot_rep = tot_bans = 0
    cats: Counter[str] = Counter()
    dists: Counter[str] = Counter()
    last_comp = None

    for i in range(days):
        d = start_day + timedelta(days=i)
        r = by_day.get(d)
        if r:
            pt = DailyStatPoint(
                day=d.isoformat(),
                new_clients=r.new_clients,
                new_contractors=r.new_contractors,
                new_jobs=r.new_jobs,
                new_chats=r.new_chats,
                new_reports=r.new_reports,
                new_bans=r.new_bans,
            )
            tot_cli += r.new_clients
            tot_pro += r.new_contractors
            tot_jobs += r.new_jobs
            tot_chats += r.new_chats
            tot_rep += r.new_reports
            tot_bans += r.new_bans
            cats.update(r.categories_json or {})
            dists.update(r.districts_json or {})
            if last_comp is None or (r.computed_at and r.computed_at > last_comp):
                last_comp = r.computed_at
        else:
            pt = DailyStatPoint(day=d.isoformat())
        series.append(pt)

    return PlatformStatsOut(
        days=days,
        totals=StatsTotals(
            new_clients=tot_cli,
            new_contractors=tot_pro,
            new_users=tot_cli + tot_pro,
            new_jobs=tot_jobs,
            new_chats=tot_chats,
            new_reports=tot_rep,
            new_bans=tot_bans,
        ),
        series=series,
        top_categories=[TopCountItem(name=k, count=v) for k, v in cats.most_common(8)],
        top_districts=[TopCountItem(name=k, count=v) for k, v in dists.most_common(8)],
        last_computed_at=last_comp,
    )


# ── global append-only journal ──
@router.get("/actions", response_model=list[JournalItem])
async def journal(limit: int = Query(100, ge=1, le=500), db: AsyncSession = Depends(get_db)):
    rows = (await db.scalars(select(AdminAction).order_by(AdminAction.id.desc()).limit(limit))).all()
    emails = await _user_emails(db, rows)
    return [_journal_out(a, emails) for a in rows]
