"""Outgoing mail, always from a background task / worker thread (never blocks a request).
EMAIL_PROVIDER=brevo → Brevo transactional API over HTTPS (production: DigitalOcean blocks SMTP);
EMAIL_PROVIDER=smtp → Gmail SMTP (local dev). Without credentials the mail is only logged and kept in OUTBOX
(dev + tests). Addresses of deleted accounts (*.invalid) never receive anything."""

import html
import logging
import re
import smtplib
import ssl
import time
from email.message import EmailMessage
from email.utils import parseaddr

import httpx

from app.core.config import settings

log = logging.getLogger("obramap.email")
OUTBOX: list[EmailMessage] = []
BREVO_URL = "https://api.brevo.com/v3/smtp/email"


class _Retry(Exception):
    """Temporary failure (network, 429, 5xx): worth another attempt."""


def send_email(to: str, subject: str, body_html: str, text: str | None = None) -> None:
    to = (to or "").strip()
    if not to or to.lower().endswith(".invalid"):
        return  # deleted account (anonymised address) or no address at all
    subject = " ".join(subject.split())  # a CR/LF would break the header
    text = text or html_to_text(body_html)
    msg = EmailMessage()
    # EmailMessage (policy.default) encodes non-ASCII headers (ñ, á, emoji) as RFC 2047 UTF-8
    msg["From"], msg["To"], msg["Subject"] = settings.SMTP_FROM, to, subject
    if settings.SMTP_REPLY_TO:
        msg["Reply-To"] = settings.SMTP_REPLY_TO
    msg.set_content(text, charset="utf-8")
    msg.add_alternative(body_html, subtype="html", charset="utf-8")

    if settings.EMAIL_PROVIDER == "brevo" and settings.BREVO_API_KEY:
        send = lambda: _send_brevo(to, subject, body_html, text)  # noqa: E731
    elif settings.EMAIL_PROVIDER == "smtp" and settings.SMTP_HOST and settings.SMTP_USER and settings.SMTP_PASSWORD:
        send = None
    else:
        OUTBOX.append(msg)
        log.info("[email not configured] to=%s subject=%s", to, subject)
        return

    for attempt in range(1, settings.EMAIL_RETRIES + 1):
        try:
            if send:
                send()
            else:
                # last SMTP attempt falls back to implicit TLS on 465 (some networks block 587). Never port 25.
                port = 465 if attempt == settings.EMAIL_RETRIES and attempt > 1 else settings.SMTP_PORT
                _send_smtp(msg, port)
            log.info("Email sent via %s to=%s subject=%s (attempt %d)", settings.EMAIL_PROVIDER, to, subject, attempt)
            return
        except _Retry as e:
            log.warning("Email to %s failed (attempt %d/%d): %s", to, attempt, settings.EMAIL_RETRIES, e)
        except Exception as e:  # a mail failure must never break the business action
            # message only: neither smtplib nor our Brevo errors contain the password / API key
            log.warning(
                "Email to %s failed (attempt %d/%d): %s: %s", to, attempt, settings.EMAIL_RETRIES, type(e).__name__, e
            )
            if isinstance(e, ValueError):  # definitive (Brevo 4xx: bad sender, bad address…)
                break
        if attempt < settings.EMAIL_RETRIES:
            time.sleep(settings.EMAIL_RETRY_PAUSE_S * attempt)
    log.error("Email to %s gave up (%s)", to, settings.EMAIL_PROVIDER)


def _send_brevo(to: str, subject: str, body_html: str, text: str) -> None:
    name, addr = parseaddr(settings.SMTP_FROM)
    payload = {
        "sender": {"name": name or "ObraMap", "email": addr},
        "to": [{"email": to}],
        "subject": subject,
        "htmlContent": body_html,
        "textContent": text,
    }
    reply_name, reply_addr = parseaddr(settings.SMTP_REPLY_TO)
    if reply_addr:
        payload["replyTo"] = {"email": reply_addr, **({"name": reply_name} if reply_name else {})}
    try:
        r = httpx.post(
            BREVO_URL,
            json=payload,
            timeout=settings.EMAIL_TIMEOUT_S,
            headers={"api-key": settings.BREVO_API_KEY, "accept": "application/json"},
        )
    except httpx.HTTPError as e:
        raise _Retry(f"{type(e).__name__}") from None  # never the request (it carries the key header)
    if r.status_code == 429 or r.status_code >= 500:
        raise _Retry(f"Brevo HTTP {r.status_code}")
    if r.status_code >= 400:
        raise ValueError(f"Brevo HTTP {r.status_code}: {r.text[:300]}")


def _send_smtp(msg: EmailMessage, port: int) -> None:
    ctx = ssl.create_default_context()
    t = settings.EMAIL_TIMEOUT_S
    if port == 465:
        with smtplib.SMTP_SSL(settings.SMTP_HOST, port, timeout=t, context=ctx) as s:
            s.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
            s.send_message(msg)
        return
    with smtplib.SMTP(settings.SMTP_HOST, port, timeout=t) as s:
        s.starttls(context=ctx)
        s.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        s.send_message(msg)


def html_to_text(s: str) -> str:
    s = re.sub(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>', r"\2: \1", s)
    s = re.sub(r"<br\s*/?>|</p>|</h2>|</blockquote>|</div>", "\n", s)
    s = html.unescape(re.sub(r"<[^>]+>", "", s))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(line.strip() for line in s.splitlines())).strip()
