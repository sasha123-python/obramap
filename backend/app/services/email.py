"""SMTP mail sent from FastAPI BackgroundTasks (runs in a worker thread, never blocks a request).
Without SMTP credentials the mail is only logged and kept in OUTBOX (dev + tests)."""
import html
import logging
import smtplib
import ssl
from email.message import EmailMessage

from app.core.config import settings

log = logging.getLogger("obramap.email")
OUTBOX: list[EmailMessage] = []


def send_email(to: str, subject: str, body_html: str) -> None:
    msg = EmailMessage()
    subject = " ".join(subject.split())  # a CR/LF would break the header
    msg["From"], msg["To"], msg["Subject"] = settings.SMTP_FROM, to, subject
    msg.set_content(html.unescape(_strip_tags(body_html)))
    msg.add_alternative(_layout(subject, body_html), subtype="html")

    if not (settings.SMTP_HOST and settings.SMTP_USER and settings.SMTP_PASSWORD):
        OUTBOX.append(msg)
        log.info("[email not configured] to=%s subject=%s", to, subject)
        return
    try:
        with smtplib.SMTP(settings.SMTP_HOST, settings.SMTP_PORT, timeout=15) as s:
            s.starttls(context=ssl.create_default_context())
            s.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            s.send_message(msg)
    except Exception:  # mail failure must never break the business action
        log.exception("Email to %s failed", to)


def _strip_tags(s: str) -> str:
    import re
    return re.sub(r"<[^>]+>", "", s.replace("<br>", "\n").replace("</p>", "\n"))


def _layout(title: str, body: str) -> str:
    return f"""<div style="background:#0f0f0f;padding:24px;font-family:Inter,Arial,sans-serif;color:#f0ede8">
<div style="max-width:520px;margin:0 auto;background:#1a1a1a;border:1px solid #2e2e2e;border-radius:12px;padding:24px">
<div style="font-weight:800;font-size:20px;margin-bottom:16px">Obra<span style="color:#f5a623">Map</span></div>
<h2 style="font-size:17px;margin:0 0 12px">{html.escape(title)}</h2>{body}
<p style="color:#888;font-size:12px;margin-top:24px">ObraMap Barcelona</p></div></div>"""
