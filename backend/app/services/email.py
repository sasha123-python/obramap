"""SMTP mail sent from FastAPI BackgroundTasks (runs in a worker thread, never blocks a request).
Without SMTP credentials the mail is only logged and kept in OUTBOX (dev + tests)."""
import html
import logging
import smtplib
import ssl
import time
from email.message import EmailMessage

from app.core.config import settings

log = logging.getLogger("obramap.email")
OUTBOX: list[EmailMessage] = []


def send_email(to: str, subject: str, body_html: str) -> None:
    msg = EmailMessage()
    subject = " ".join(subject.split())  # a CR/LF would break the header
    # EmailMessage (policy.default) encodes non-ASCII headers (ñ, á, emoji) as RFC 2047 UTF-8
    msg["From"], msg["To"], msg["Subject"] = settings.SMTP_FROM, to, subject
    if settings.SMTP_REPLY_TO:
        msg["Reply-To"] = settings.SMTP_REPLY_TO
    msg.set_content(html.unescape(_strip_tags(body_html)), charset="utf-8")
    msg.add_alternative(_layout(subject, body_html), subtype="html", charset="utf-8")

    if not (settings.SMTP_HOST and settings.SMTP_USER and settings.SMTP_PASSWORD):
        OUTBOX.append(msg)
        log.info("[email not configured] to=%s subject=%s", to, subject)
        return
    # last attempt falls back to implicit TLS on 465 (some networks block 587). Never port 25.
    for attempt in range(1, settings.SMTP_RETRIES + 1):
        port = 465 if attempt == settings.SMTP_RETRIES and attempt > 1 else settings.SMTP_PORT
        try:
            _send(msg, port)
            log.info("Email sent to=%s subject=%s (attempt %d, port %d)", to, subject, attempt, port)
            return
        except Exception as e:  # mail failure must never break the business action
            # message only: smtplib errors never contain the password
            log.warning("Email to %s failed (attempt %d/%d, port %d): %s: %s",
                        to, attempt, settings.SMTP_RETRIES, port, type(e).__name__, e)
            if attempt < settings.SMTP_RETRIES:
                time.sleep(settings.SMTP_RETRY_PAUSE_S * attempt)
    log.error("Email to %s gave up after %d attempts", to, settings.SMTP_RETRIES)


def _send(msg: EmailMessage, port: int) -> None:
    ctx = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(settings.SMTP_HOST, port, timeout=15, context=ctx) as s:
            s.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            s.send_message(msg)
        return
    with smtplib.SMTP(settings.SMTP_HOST, port, timeout=15) as s:
        s.starttls(context=ctx)
        s.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        s.send_message(msg)


def _strip_tags(s: str) -> str:
    import re
    return re.sub(r"<[^>]+>", "", s.replace("<br>", "\n").replace("</p>", "\n"))


def _layout(title: str, body: str) -> str:
    return f"""<div style="background:#0f0f0f;padding:24px;font-family:Inter,Arial,sans-serif;color:#f0ede8">
<div style="max-width:520px;margin:0 auto;background:#1a1a1a;border:1px solid #2e2e2e;border-radius:12px;padding:24px">
<div style="font-weight:800;font-size:20px;margin-bottom:16px">Obra<span style="color:#f5a623">Map</span></div>
<h2 style="font-size:17px;margin:0 0 12px">{html.escape(title)}</h2>{body}
<p style="color:#888;font-size:12px;margin-top:24px">ObraMap Barcelona</p></div></div>"""
