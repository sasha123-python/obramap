"""Banned accounts keep only an HMAC of their e-mail; reports can expire without touching the admin journal.

- users.banned_email_hash (HMAC-SHA256 of the trimmed lowercase address, key BAN_HASH_SECRET)
- admin_actions.report_id loses its FK: reports are deleted after 2 years, and ON DELETE SET NULL would be an
  UPDATE that the append-only trigger refuses. The journal keeps the historical number.
- accounts banned before this revision are anonymised now, the same way app.api.account.anonymize_account
  (banned=True) does it at ban time: snapshot of that logic, as migrations must not import app code that changes.

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-05 12:00:00
"""
import hashlib
import hmac
import json

import sqlalchemy as sa
from alembic import op

from app.core.config import CHAT_UPLOAD_DIR, UPLOAD_DIR, settings

revision = '0021'
down_revision = '0020'
branch_labels = None
depends_on = None


def _hash(email: str) -> str:
    return hmac.new(settings.BAN_HASH_SECRET.encode(), email.strip().lower().encode(), hashlib.sha256).hexdigest()


def _unlink(folder, names) -> None:
    for n in names:
        if n and "/" not in n and "\\" not in n:
            (folder / n).unlink(missing_ok=True)


def upgrade() -> None:
    op.add_column('users', sa.Column('banned_email_hash', sa.String(length=64), nullable=True))
    op.create_index('ix_users_banned_email_hash', 'users', ['banned_email_hash'])
    op.drop_constraint('fk_admin_actions_report_id_reports', 'admin_actions', type_='foreignkey')

    conn = op.get_bind()
    banned = conn.execute(sa.text("SELECT id, email FROM users WHERE banned_at IS NOT NULL")).all()
    files_public, files_chat = [], []
    for uid, email in banned:
        p = {"u": uid}
        if not email.endswith(".invalid"):
            conn.execute(sa.text("UPDATE users SET banned_email_hash = :h WHERE id = :u"), {**p, "h": _hash(email)})
        photos = conn.execute(sa.text("SELECT photos FROM contractor_profiles WHERE user_id = :u"), p).scalar()
        if photos:
            files_public += photos if isinstance(photos, list) else json.loads(photos)
        conn.execute(sa.text("DELETE FROM contractor_profiles WHERE user_id = :u"), p)
        # quotes: other people's deals keep price/status, lose the text
        conn.execute(sa.text("""UPDATE jobs SET status = 'open' WHERE status = 'in_progress' AND id IN
            (SELECT job_id FROM quotes WHERE contractor_id = :u AND status = 'accepted')"""), p)
        conn.execute(sa.text("""UPDATE quotes SET status = 'withdrawn' WHERE contractor_id = :u AND (status = 'pending'
            OR (status = 'accepted' AND job_id IN (SELECT id FROM jobs WHERE status = 'open')))"""), p)
        conn.execute(sa.text("UPDATE quotes SET message = '' WHERE contractor_id = :u"), p)
        files_chat += [r[0] for r in conn.execute(
            sa.text("SELECT photo FROM messages WHERE sender_id = :u AND photo IS NOT NULL"), p)]
        conn.execute(sa.text("""UPDATE messages SET body = CASE WHEN kind = 'quote' THEN '' ELSE 'Mensaje eliminado' END,
            photo = NULL, meta = NULL WHERE sender_id = :u"""), p)
        for table in ('saved_replies', 'offer_templates', 'email_tokens'):
            conn.execute(sa.text(f"DELETE FROM {table} WHERE user_id = :u"), p)
        conn.execute(sa.text("UPDATE consent_logs SET user_id = NULL WHERE user_id = :u"), p)
        conn.execute(sa.text("""UPDATE users SET email = 'banned-' || id || '@deleted.invalid', pending_email = NULL,
            name = 'Usuario suspendido', phone = NULL, password_hash = NULL, google_sub = NULL, is_active = false,
            newsletter = false, notify_messages = false, notify_reminders = false,
            token_version = COALESCE(token_version, 0) + 1 WHERE id = :u"""), p)
    _unlink(UPLOAD_DIR, files_public)
    _unlink(CHAT_UPLOAD_DIR, files_chat)


def downgrade() -> None:
    # the anonymisation cannot be undone
    op.create_foreign_key('fk_admin_actions_report_id_reports', 'admin_actions', 'reports',
                          ['report_id'], ['id'], ondelete='SET NULL', postgresql_not_valid=True)
    op.drop_index('ix_users_banned_email_hash', table_name='users')
    op.drop_column('users', 'banned_email_hash')
