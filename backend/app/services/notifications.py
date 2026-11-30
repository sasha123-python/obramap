"""Business emails in Spanish (HTML + plain text, ObraMap dark style). Take plain values only — they run after
the request ends. Every mail links to the notification settings. Who may be emailed is decided by the caller:
new messages / proposals respect `notify_messages`, reminders `notify_reminders`; payment and dispute mails
are part of the protected payment and always go. Deleted accounts (*.invalid) are skipped in send_email."""
from html import escape as e

from app.core.config import settings
from app.services.email import send_email

SETTINGS_PATH = "/dashboard.html#cuenta"


def eur(cents: int) -> str:
    return f"{cents / 100:,.2f} €".replace(",", "X").replace(".", ",").replace("X", ".")


def _btn(path: str, label: str) -> str:
    return (f'<p style="margin:20px 0"><a href="{settings.public_origin}{path}" style="display:inline-block;'
            f'background:#f5a623;color:#000;padding:11px 20px;border-radius:10px;text-decoration:none;'
            f'font-weight:600">{e(label)}</a></p>')


def _layout(title: str, body: str) -> str:
    link = settings.public_origin + SETTINGS_PATH
    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(title)}</title></head>
<body style="margin:0;background:#0f0f0f">
<div style="background:#0f0f0f;padding:24px 12px;font-family:Inter,Arial,sans-serif;color:#f0ede8;line-height:1.55">
<div style="max-width:520px;margin:0 auto;background:#1a1a1a;border:1px solid #2e2e2e;border-radius:12px;padding:24px">
<div style="font-family:Syne,Arial,sans-serif;font-weight:800;font-size:22px;margin-bottom:18px">Obra<span style="color:#f5a623">Map</span></div>
<h2 style="font-size:17px;margin:0 0 12px;color:#f0ede8">{e(title)}</h2>{body}
<hr style="border:0;border-top:1px solid #2e2e2e;margin:24px 0 12px">
<p style="color:#888;font-size:12px;margin:0">ObraMap Barcelona · Recibes este correo por tu actividad en ObraMap.
<a href="{link}" style="color:#f5a623">Configurar avisos por correo</a></p></div></div></body></html>"""


def _text(title: str, body_text: str) -> str:
    return (f"ObraMap\n\n{title}\n\n{body_text}\n\n--\nObraMap Barcelona. Recibes este correo por tu actividad en "
            f"ObraMap.\nConfigurar avisos por correo: {settings.public_origin}{SETTINGS_PATH}\n")


def _send(to: str, subject: str, paragraphs: list[str], button: tuple[str, str] | None = None,
          quote: str | None = None) -> None:
    """paragraphs are plain text (escaped here); one optional quoted block and one button."""
    html = "".join(f"<p>{e(p)}</p>" for p in paragraphs)
    text = "\n\n".join(paragraphs)
    if quote:
        html += ('<blockquote style="border-left:3px solid #f5a623;margin:0 0 12px;padding:6px 12px;color:#ccc">'
                 f"{e(quote)}</blockquote>")
        text += f"\n\n> {quote}"
    if button:
        html += _btn(*button)
        text += f"\n\n{button[1]}: {settings.public_origin}{button[0]}"
    send_email(to, subject, _layout(subject, html), _text(subject, text))


# ── account ──
def welcome(to: str, name: str, role: str) -> None:
    what = ("Publica tu obra en el mapa y recibe presupuestos de profesionales cercanos." if role == "client"
            else "Completa tu perfil y envía presupuestos a las obras cercanas.")
    _send(to, "Tu cuenta de ObraMap está lista",
          [f"Hola {name},", f"Hemos creado tu cuenta en ObraMap con este correo. {what}",
           "Si no has sido tú, responde a este correo y la eliminaremos."], ("/", "Ir a ObraMap"))


def verify_email(to: str, name: str, role: str, link: str, hours: int) -> None:
    """Sign-up with email + password: welcome + the one-time confirmation link (always sent)."""
    what = ("publicar obras, escribir a profesionales y pagar" if role == "client"
            else "enviar presupuestos, escribir a clientes y cobrar")
    _send(to, "Confirma tu email en ObraMap",
          [f"Hola {name},", "Gracias por crear tu cuenta en ObraMap. Confirma que este correo es tuyo para poder "
                            f"{what}.",
           f"El enlace funciona una sola vez y caduca en {hours} horas. Si no has creado una cuenta, ignora este "
           "correo."], (link, "Confirmar mi email"))


def confirm_new_email(to: str, name: str, link: str, hours: int) -> None:
    _send(to, "Confirma tu nuevo email en ObraMap",
          [f"Hola {name},", "Has pedido usar este correo en tu cuenta de ObraMap. Hasta que lo confirmes seguirás "
                            "usando el anterior.",
           f"El enlace funciona una sola vez y caduca en {hours} horas. Si no lo has pedido tú, ignora este correo."],
          (link, "Confirmar nuevo email"))


def email_change_requested(to: str, name: str, new_email: str) -> None:
    """To the OLD address: someone with the session asked to move the account elsewhere."""
    _send(to, "Cambio de email solicitado en ObraMap",
          [f"Hola {name},", f"Se ha pedido cambiar el email de tu cuenta a {new_email}. El cambio solo se hará si se "
                            "confirma desde esa dirección.",
           "Si no has sido tú, entra en ObraMap, cancela el cambio en «Mi cuenta» y cambia tu contraseña."],
          (SETTINGS_PATH, "Ir a Mi cuenta"))


def email_changed(to: str, name: str, new_email: str) -> None:
    _send(to, "El email de tu cuenta de ObraMap ha cambiado",
          [f"Hola {name},", f"Tu cuenta usa ahora {new_email}. A esta dirección ya no enviaremos avisos.",
           "Si no has sido tú, responde a este correo enseguida."])


def register_attempt(to: str, name: str, *, verified: bool) -> None:
    """Sent to the real email owner when someone tries to sign up again with their address."""
    detail = ("Ya tienes una cuenta en ObraMap con este correo; tu cuenta sigue segura."
              if verified else
              "Existe una cuenta pendiente de confirmar con este correo. Si fuiste tú, confirma el enlace "
              "anterior o usa «¿Olvidaste tu contraseña?» para recuperar el acceso.")
    _send(to, "Alguien intentó registrarse con tu email en ObraMap",
          [f"Hola {name},",
           f"Alguien ha intentado crear una cuenta en ObraMap usando esta dirección de correo. {detail}",
           "Si no has sido tú, puedes ignorar este mensaje."],
          ("/", "Ir a ObraMap"))


def password_reset(to: str, name: str, link: str, hours: int) -> None:
    dur = "1 hora" if hours == 1 else f"{hours} horas"
    _send(to, "Restablece tu contraseña en ObraMap",
          [f"Hola {name},",
           "Hemos recibido una solicitud para cambiar la contraseña de tu cuenta de ObraMap.",
           f"El enlace funciona una sola vez y caduca en {dur}. Si no lo has pedido tú, ignora este correo."],
          (link, "Elegir nueva contraseña"))


def password_changed(to: str, name: str) -> None:
    _send(to, "Tu contraseña de ObraMap ha cambiado",
          [f"Hola {name},",
           "La contraseña de tu cuenta de ObraMap se ha actualizado y se han cerrado todas las sesiones anteriores.",
           "Si no has sido tú, restablece tu contraseña de nuevo o responde a este correo enseguida."],
          ("/", "Ir a ObraMap"))


# ── chat + proposals (notify_messages) ──
def new_message(to: str, name: str, from_name: str, preview: str, conversation_id: int) -> None:
    _send(to, f"Nuevo mensaje de {from_name}", [f"Hola {name},", f"{from_name} te ha escrito en ObraMap:"],
          (f"/messages.html?c={conversation_id}", "Responder"), quote=preview)


def new_quote(to: str, client_name: str, job_title: str, pro_name: str, price_cents: int, job_id: int) -> None:
    _send(to, f"Nuevo presupuesto para «{job_title}»",
          [f"Hola {client_name},", f"{pro_name} te ha enviado un presupuesto de {eur(price_cents)} para «{job_title}»."],
          (f"/dashboard.html#job-{job_id}", "Ver presupuestos"))


def quote_accepted(to: str, pro_name: str, job_title: str, price_cents: int) -> None:
    _send(to, f"¡Tu presupuesto para «{job_title}» ha sido aceptado!",
          [f"Hola {pro_name},", f"El cliente ha aceptado tu presupuesto de {eur(price_cents)}. "
                                "Recibirás otro aviso cuando el pago quede reservado."],
          ("/dashboard.html", "Ir a mi panel"))


def quote_rejected(to: str, pro_name: str, job_title: str) -> None:
    _send(to, f"Presupuesto no seleccionado: «{job_title}»",
          [f"Hola {pro_name},", f"El cliente ha elegido otro presupuesto para «{job_title}». "
                                "¡Hay más obras esperándote en el mapa!"], ("/", "Ver obras"))


# ── reminders (notify_reminders) ──
def reminder(to: str, name: str, job_title: str, text_: str) -> None:
    _send(to, f"Recordatorio: «{job_title}»", [f"Hola {name},", text_], ("/messages.html", "Ir a mis mensajes"))


# ── protected payment (always sent) ──
def payment_held(to: str, pro_name: str, job_title: str, amount_cents: int) -> None:
    _send(to, f"Pago reservado: «{job_title}»",
          [f"Hola {pro_name},", f"El cliente ha pagado {eur(amount_cents)}. ObraMap guarda el dinero hasta que el "
                                "cliente confirme que la obra está terminada. ¡Puedes empezar!"],
          ("/dashboard.html", "Ir a mi panel"))


def payment_held_client(to: str, name: str, job_title: str, amount_cents: int) -> None:
    _send(to, f"Pago reservado: «{job_title}»",
          [f"Hola {name},", f"Hemos recibido tu pago de {eur(amount_cents)}. Queda reservado en ObraMap y solo se "
                            "transfiere al profesional cuando confirmes que la obra está terminada."],
          ("/dashboard.html", "Ver mi obra"))


def work_done(to: str, name: str, job_title: str, pro_name: str, days: int) -> None:
    _send(to, f"Obra marcada como «Hecho»: «{job_title}»",
          [f"Hola {name},", f"{pro_name} ha marcado la obra como terminada. Revísala y confirma para liberar el pago. "
                            "Si algo no está bien, abre una disputa.",
           f"Si no respondes en {days} días, la obra se confirmará automáticamente."],
          ("/dashboard.html", "Revisar y confirmar"))


def payout_sent(to: str, pro_name: str, job_title: str, amount_cents: int) -> None:
    _send(to, f"Has cobrado «{job_title}»",
          [f"Hola {pro_name},", f"El cliente ha confirmado la obra. Hemos transferido {eur(amount_cents)} a tu "
                                "cuenta de Stripe."], ("/dashboard.html", "Ver mis cobros"))


def refunded(to: str, name: str, job_title: str, amount_cents: int) -> None:
    _send(to, f"Reembolso de «{job_title}»",
          [f"Hola {name},", f"Hemos devuelto {eur(amount_cents)} a tu tarjeta. Puede tardar 5–10 días en aparecer."])


def refund_failed(to: str, name: str, job_title: str) -> None:
    _send(to, f"No se pudo completar el reembolso de «{job_title}»",
          [f"Hola {name},", "Stripe no pudo devolver el pago. El dinero sigue reservado y seguro; vuelve a pedir el "
                            "reembolso desde tu panel."], ("/dashboard.html", "Ir a mi panel"))


def job_cancelled(to: str, pro_name: str, job_title: str) -> None:
    _send(to, f"Obra cancelada: «{job_title}»", [f"Hola {pro_name},", f"El cliente ha cancelado la obra «{job_title}»."])


def dispute_opened(to: str, name: str, job_title: str, reason: str, *, for_client: bool) -> None:
    first = ("Hemos recibido tu disputa. El pago queda congelado y ObraMap la revisará con los dos."
             if for_client else "El cliente ha abierto una disputa sobre la obra. El pago queda congelado hasta "
                                "que ObraMap la resuelva; puedes explicar tu versión en el chat.")
    _send(to, f"Disputa abierta: «{job_title}»", [f"Hola {name},", first], ("/messages.html", "Ir al chat"),
          quote=reason[:300])


def dispute_resolved(to: str, name: str, job_title: str, action: str, comment: str | None = None,
                     amount_cents: int | None = None) -> None:
    what = ("a favor del cliente: se le devolverá el pago" if action == "refund"
            else "a favor del profesional: el pago se le transferirá")
    if amount_cents is not None:
        what += f" ({eur(amount_cents)})"
    _send(to, f"Disputa resuelta: «{job_title}»", [f"Hola {name},", f"ObraMap ha resuelto la disputa {what}."]
          + (["Decisión de ObraMap:"] if comment else []),
          ("/dashboard.html", "Ir a mi panel"), quote=comment[:1000] if comment else None)
