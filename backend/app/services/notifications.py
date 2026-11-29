"""Business notifications (Spanish). Take plain values only — they run after the request ends."""
from html import escape as e

from app.core.config import settings
from app.services.email import send_email


def eur(cents: int) -> str:
    return f"{cents / 100:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


def _btn(path: str, label: str) -> str:
    return (f'<p><a href="{settings.public_origin}{path}" style="display:inline-block;background:#f5a623;'
            f'color:#000;padding:10px 18px;border-radius:8px;text-decoration:none;font-weight:600">{e(label)}</a></p>')


def welcome(to: str, name: str, role: str) -> None:
    what = ("Publica tu obra en el mapa y recibe presupuestos de profesionales cercanos." if role == "client"
            else "Completa tu perfil y envía presupuestos a las obras cercanas.")
    send_email(to, "Tu cuenta de ObraMap está lista",
               f"<p>Hola {e(name)},</p><p>Hemos creado tu cuenta en ObraMap con este correo. {e(what)}</p>"
               "<p>Si no has sido tú, responde a este correo y la eliminaremos.</p>" + _btn("/", "Ir a ObraMap"))


def new_quote(to: str, client_name: str, job_title: str, pro_name: str, price_cents: int, job_id: int) -> None:
    send_email(to, f"Nuevo presupuesto para «{job_title}»",
               f"<p>Hola {e(client_name)},</p><p><b>{e(pro_name)}</b> te ha enviado un presupuesto de "
               f"<b>{eur(price_cents)}</b> para «{e(job_title)}».</p>" + _btn(f"/dashboard.html#job-{job_id}", "Ver presupuestos"))


def quote_accepted(to: str, pro_name: str, job_title: str, price_cents: int) -> None:
    send_email(to, f"¡Tu presupuesto para «{job_title}» ha sido aceptado!",
               f"<p>Hola {e(pro_name)},</p><p>El cliente ha aceptado tu presupuesto de <b>{eur(price_cents)}</b>. "
               f"Recibirás otro aviso cuando el pago quede reservado.</p>" + _btn("/dashboard.html", "Ir a mi panel"))


def quote_rejected(to: str, pro_name: str, job_title: str) -> None:
    send_email(to, f"Presupuesto no seleccionado: «{job_title}»",
               f"<p>Hola {e(pro_name)},</p><p>El cliente ha elegido otro presupuesto para «{e(job_title)}». "
               f"¡Hay más obras esperándote en el mapa!</p>" + _btn("/", "Ver obras"))


def payment_held(to: str, pro_name: str, job_title: str, amount_cents: int) -> None:
    send_email(to, f"Pago reservado: «{job_title}»",
               f"<p>Hola {e(pro_name)},</p><p>El cliente ha pagado <b>{eur(amount_cents)}</b>. ObraMap guarda el dinero "
               f"hasta que el cliente confirme que la obra está terminada. ¡Puedes empezar!</p>" + _btn("/dashboard.html", "Ir a mi panel"))


def payout_sent(to: str, pro_name: str, job_title: str, amount_cents: int) -> None:
    send_email(to, f"Has cobrado «{job_title}»",
               f"<p>Hola {e(pro_name)},</p><p>El cliente ha confirmado la obra. Hemos transferido <b>{eur(amount_cents)}</b> "
               f"a tu cuenta de Stripe.</p>" + _btn("/dashboard.html", "Ver mis cobros"))


def refunded(to: str, name: str, job_title: str, amount_cents: int) -> None:
    send_email(to, f"Reembolso de «{job_title}»",
               f"<p>Hola {e(name)},</p><p>Hemos devuelto <b>{eur(amount_cents)}</b> a tu tarjeta. "
               f"Puede tardar 5–10 días en aparecer.</p>")


def refund_failed(to: str, name: str, job_title: str) -> None:
    send_email(to, f"No se pudo completar el reembolso de «{job_title}»",
               f"<p>Hola {e(name)},</p><p>Stripe no pudo devolver el pago. El dinero sigue reservado y seguro; "
               f"vuelve a pedir el reembolso desde tu panel.</p>" + _btn("/dashboard.html", "Ir a mi panel"))


def job_cancelled(to: str, pro_name: str, job_title: str) -> None:
    send_email(to, f"Obra cancelada: «{job_title}»",
               f"<p>Hola {e(pro_name)},</p><p>El cliente ha cancelado la obra «{e(job_title)}».</p>")


def new_message(to: str, name: str, from_name: str, preview: str, conversation_id: int) -> None:
    send_email(to, f"Nuevo mensaje de {from_name}",
               f"<p>Hola {e(name)},</p><p><b>{e(from_name)}</b> te ha escrito en ObraMap:</p>"
               f"<blockquote style=\"border-left:3px solid #f5a623;margin:0;padding:6px 12px;color:#ccc\">{e(preview)}</blockquote>"
               + _btn(f"/messages.html?c={conversation_id}", "Responder"))


def reminder(to: str, name: str, job_title: str, text_: str) -> None:
    send_email(to, f"Recordatorio: «{job_title}»",
               f"<p>Hola {e(name)},</p><p>{e(text_)}</p>" + _btn("/messages.html", "Ir a mis mensajes"))
