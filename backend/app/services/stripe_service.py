"""Thin wrapper over the Stripe SDK (StripeClient, API 2026-11-18). Test mode only.
Flow — "separate charges and transfers":
  1. Checkout Session on the platform, payment_intent_data.transfer_group = job-<id>
  2. funds stay in the platform balance (held)
  3. client confirms → Transfer(amount - fee, destination=connected account, source_transaction=charge)
  4. cancel before transfer → Refund(payment_intent)
  5. refund after the transfer → TransferReversal first (with separate charges a refund never touches the
     transfer and `reverse_transfer` only applies to destination charges), then Refund
"""
import hashlib
from functools import lru_cache

import stripe
from fastapi import HTTPException, status

from app.core.config import settings


class StripeNotConfigured(HTTPException):
    def __init__(self):
        super().__init__(status.HTTP_503_SERVICE_UNAVAILABLE, "Pagos no configurados (faltan claves de Stripe en modo test)")


@lru_cache
def client() -> stripe.StripeClient:
    if not settings.stripe_enabled:  # refuses anything that is not sk_test_...
        raise StripeNotConfigured()
    return stripe.StripeClient(settings.STRIPE_SECRET_KEY)


MIN_CHARGE_CENTS = 50  # Stripe minimum charge for EUR (docs.stripe.com/currencies#minimum-and-maximum-charge-amounts)


def fee_for(amount_cents: int) -> int:
    """Platform fee in whole cents: amount × PLATFORM_FEE_PERCENT / 100 rounded half-up
    (3333 → 333, 55 → 6, 54 → 5). The contractor gets the rest. Integer math only; always < amount."""
    return min((amount_cents * settings.PLATFORM_FEE_PERCENT + 50) // 100, amount_cents - 1)


def transfer_group(job_id: int) -> str:
    return f"job-{job_id}"


def env_tag() -> str:
    """Short id of this deployment. Dev and prod share one Stripe test account, so idempotency keys and
    metadata carry it: otherwise payment 1 in prod reuses dev's keys (Stripe error) and dev's events,
    which reach the prod webhook too, would update prod's payment 1."""
    return hashlib.sha256(settings.public_origin.encode()).hexdigest()[:10]


def is_foreign(metadata) -> bool:
    env = (metadata or {}).get("env")
    return bool(env) and env != env_tag()


def is_own(metadata) -> bool:
    """Strict check for irreversible actions (automatic refunds): untagged objects may come from
    an older build of another deployment on the same Stripe account."""
    return (metadata or {}).get("env") == env_tag()


# ── Connect (Express dashboard via controller properties) ──
def create_connected_account(email: str, user_id: int) -> str:
    """Accounts v2 (required for new platforms: Stripe-managed risk).
    Express Dashboard; `recipient` receives our Transfers, `merchant` is required by managed risk.
    Verified in test mode: platform-owned losses are refused for new platforms, and recipient-only
    configs cannot use losses_collector=stripe. The id (acct_...) works with v1 links/retrieve/transfers."""
    acct = client().v2.core.accounts.create({
        "contact_email": email,
        "display_name": email.split("@")[0][:60],
        "dashboard": "express",
        "identity": {"country": "es"},
        "configuration": {
            "merchant": {"capabilities": {"card_payments": {"requested": True}}},
            "recipient": {"capabilities": {"stripe_balance": {"stripe_transfers": {"requested": True}}}},
        },
        "defaults": {"responsibilities": {"fees_collector": "application", "losses_collector": "stripe"}},
        "metadata": {"user_id": str(user_id), "env": env_tag()},
    }, {"idempotency_key": f"{env_tag()}-acct-v2-user-{user_id}"})
    return acct.id


def onboarding_link(account_id: str) -> str:
    base = settings.public_origin
    link = client().v1.account_links.create({
        "account": account_id,
        "type": "account_onboarding",
        "refresh_url": f"{base}/api/payments/connect/refresh",
        "return_url": f"{base}/dashboard.html?onboarding=done",
    })
    return link.url


def account_ready(account_id: str) -> bool:
    acct = client().v1.accounts.retrieve(account_id)
    return account_is_ready(acct)


def account_is_ready(acct) -> bool:
    a = acct.to_dict() if hasattr(acct, "to_dict") else acct
    return bool(a.get("details_submitted") and (a.get("capabilities") or {}).get("transfers") == "active")


# ── Payments ──
def create_checkout(*, payment_id: int, job_id: int, title: str, amount_cents: int, email: str,
                    attempt: str, conversation_id: int | None = None) -> tuple[str, str]:
    base = settings.public_origin
    back = f"{base}/messages.html?c={conversation_id}&" if conversation_id else f"{base}/dashboard.html?"
    s = client().v1.checkout.sessions.create({
        "mode": "payment",
        "customer_email": email,
        "line_items": [{
            "quantity": 1,
            "price_data": {"currency": settings.CURRENCY, "unit_amount": amount_cents,
                           "product_data": {"name": f"ObraMap · {title[:80]}"}},
        }],
        "payment_intent_data": {
            "transfer_group": transfer_group(job_id),
            "metadata": {"payment_id": str(payment_id), "job_id": str(job_id), "env": env_tag()},
        },
        "metadata": {"payment_id": str(payment_id), "job_id": str(job_id), "env": env_tag()},
        "success_url": f"{back}paid={job_id}#job-{job_id}",
        "cancel_url": f"{back}cancelled={job_id}#job-{job_id}",
    }, {"idempotency_key": f"{env_tag()}-checkout-{payment_id}-{attempt}"})
    return s.id, s.url


def charge_of(payment_intent_id: str) -> str | None:
    pi = client().v1.payment_intents.retrieve(payment_intent_id)
    ch = pi.to_dict().get("latest_charge")
    return ch.get("id") if isinstance(ch, dict) else ch


def intent_metadata(payment_intent_id: str) -> dict:
    """Our metadata on a PaymentIntent (payment_id, job_id, env). Used when an event about the charge
    (e.g. a chargeback) arrives before checkout.session.completed linked the intent to the payment."""
    return client().v1.payment_intents.retrieve(payment_intent_id).to_dict().get("metadata") or {}


def charge_fee(charge_id: str) -> int | None:
    """Stripe's processing fee for the charge in cents (balance transaction), None while it is not known.
    Stripe keeps it on refunds too, so the platform always pays it (admin.html shows it before deciding)."""
    ch = client().v1.charges.retrieve(charge_id, {"expand": ["balance_transaction"]}).to_dict()
    bt = ch.get("balance_transaction")
    return bt.get("fee") if isinstance(bt, dict) else None


def transfer_reversed(transfer_id: str) -> tuple[int, int]:
    """(amount_reversed, amount) of a transfer: the result of an automatic reversal after a lost chargeback."""
    t = client().v1.transfers.retrieve(transfer_id).to_dict()
    return t.get("amount_reversed") or 0, t.get("amount") or 0


def checkout_state(session_id: str) -> tuple[str, str | None]:
    """(status, url): status is 'open' | 'complete' | 'expired'; the url only while the session is open.
    A failed async payment also leaves the session 'complete'."""
    s = client().v1.checkout.sessions.retrieve(session_id)
    return s.status, (s.url if s.status == "open" else None)


def expire_checkout(session_id: str) -> None:
    try:
        client().v1.checkout.sessions.expire(session_id)
    except stripe.InvalidRequestError:
        pass  # already completed or expired


def create_transfer(*, payment_id: int, job_id: int, amount_cents: int, destination: str, charge_id: str,
                    attempt: int = 0) -> str:
    """`attempt` > 0 only after a definitive Stripe error (that error is cached under the old key).
    After a network error the outcome is unknown: the caller keeps the attempt, so Stripe dedupes."""
    key = f"{env_tag()}-transfer-{payment_id}" + (f"-r{attempt}" if attempt else "")
    t = client().v1.transfers.create({
        "amount": amount_cents,
        "currency": settings.CURRENCY,
        "destination": destination,
        "transfer_group": transfer_group(job_id),
        "source_transaction": charge_id,  # runs once the charge funds are available
        "metadata": {"payment_id": str(payment_id), "job_id": str(job_id), "env": env_tag()},
    }, {"idempotency_key": key})
    return t.id


def reverse_transfer(*, payment_id: int, transfer_id: str) -> str:
    """Full reversal: money back from the contractor's balance to the platform (fails if they already
    paid it out and have no balance — the caller reports the Stripe error)."""
    r = client().v1.transfers.reversals.create(transfer_id, {
        "metadata": {"payment_id": str(payment_id), "env": env_tag()},
    }, {"idempotency_key": f"{env_tag()}-reversal-{transfer_id}"})
    return r.id


def create_refund(*, payment_id: int, payment_intent_id: str, attempt: str = "1") -> str:
    r = client().v1.refunds.create({
        "payment_intent": payment_intent_id,
        "metadata": {"payment_id": str(payment_id), "env": env_tag()},
    }, {"idempotency_key": f"{env_tag()}-refund-{payment_intent_id}-{attempt}"})
    return r.id


def verify_event(payload: bytes, sig_header: str | None):
    """Raises ValueError / stripe.SignatureVerificationError on a bad payload or signature."""
    secrets_ = [s for s in (settings.STRIPE_WEBHOOK_SECRET, settings.STRIPE_CONNECT_WEBHOOK_SECRET) if s]
    if not secrets_:
        raise StripeNotConfigured()
    last: Exception | None = None
    for sec in secrets_:  # platform endpoint and Connect endpoint may have different secrets
        try:
            return stripe.Webhook.construct_event(payload, sig_header, sec)
        except stripe.SignatureVerificationError as e:
            last = e
    raise last  # type: ignore[misc]
