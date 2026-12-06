"""Business emails in ES / EN / RU / CA (HTML + plain text, ObraMap dark style). Take plain values only —
they run after the request ends. Every mail links to the notification settings. Who may be emailed is decided
by the caller: new messages / proposals respect `notify_messages`, reminders `notify_reminders`; account security
and moderation mails always go. Deleted accounts (*.invalid) are skipped in send_email."""

from html import escape as e

from app.core.config import settings
from app.services.email import send_email

SETTINGS_PATH = "/dashboard.html#cuenta"
SUPPORTED_LANGS = ("es", "en", "ru", "ca")


def _norm_lang(lang: str | None) -> str:
    return lang if lang in SUPPORTED_LANGS else "es"


def eur(cents: int, lang: str = "es") -> str:
    """1234,50 € in the reader's format: es/ca 1.234,50 €, ru 1 234,50 €, en €1,234.50."""
    s = f"{cents / 100:,.2f}"
    lang = _norm_lang(lang)
    if lang == "en":
        return f"€{s}"
    thousands = " " if lang == "ru" else "."
    return s.replace(",", "X").replace(".", ",").replace("X", thousands) + " €"


# chat cards in the new-message email (the stored body is Spanish)
_PREVIEW = {
    "photo": {"es": "📷 Foto", "en": "📷 Photo", "ru": "📷 Фото", "ca": "📷 Foto"},
    "quote": {
        "es": "💶 Nueva propuesta",
        "en": "💶 New estimate",
        "ru": "💶 Новое предложение",
        "ca": "💶 Nova proposta",
    },
    "info": {
        "es": "📋 Detalles de la obra",
        "en": "📋 Job details",
        "ru": "📋 Детали заказа",
        "ca": "📋 Detalls de l'obra",
    },
}

# reminder system messages (same codes as app.core.messages.SYSTEM)
_REMIND = {
    "remind_quote": {
        "es": "La propuesta de {name} ({price}) sigue pendiente. Acéptala o recházala para que sepa a qué atenerse.",
        "en": "The estimate from {name} ({price}) is still pending. Accept or decline it so they know where they stand.",
        "ru": "Предложение от {name} ({price}) всё ещё ждёт ответа. Примите или отклоните его, чтобы мастер знал, как быть.",
        "ca": "La proposta de {name} ({price}) continua pendent. Accepta-la o rebutja-la perquè sàpiga a què atenir-se.",
    },
    "remind_confirm": {
        "es": "El profesional marcó el trabajo como terminado. Confírmalo en ObraMap cuando esté todo listo para poder dejar una valoración.",
        "en": "The professional marked the work as finished. Confirm it on ObraMap when everything is ready so you can leave a review.",
        "ru": "Мастер отметил работу как выполненную. Подтвердите её в ObraMap, когда всё будет готово, чтобы оставить отзыв.",
        "ca": "El professional ha marcat la feina com a acabada. Confirma-la a ObraMap quan tot estigui llest per poder deixar una valoració.",
    },
}

# report / warning reasons (keys of app.models.moderation.REPORT_REASONS)
REASONS = {
    "no_payment": {"es": "No pagó", "en": "Did not pay", "ru": "Не заплатил(а)", "ca": "No va pagar"},
    "no_show": {
        "es": "No se presentó",
        "en": "Did not show up",
        "ru": "Не пришёл (не пришла)",
        "ca": "No es va presentar",
    },
    "bad_work": {
        "es": "Trabajo mal hecho",
        "en": "Poor workmanship",
        "ru": "Плохо выполненная работа",
        "ca": "Feina mal feta",
    },
    "abusive": {
        "es": "Trato abusivo",
        "en": "Abusive behaviour",
        "ru": "Оскорбительное поведение",
        "ca": "Tracte abusiu",
    },
    "spam_scam": {"es": "Spam o estafa", "en": "Spam or scam", "ru": "Спам или мошенничество", "ca": "Spam o estafa"},
    "other": {"es": "Otro", "en": "Other", "ru": "Другое", "ca": "Altres"},
}


def reason_label(key: str, lang: str = "es") -> str:
    return REASONS.get(key, {}).get(_norm_lang(lang), key)


_FOOTER = {
    "es": ("ObraMap Barcelona · Recibes este correo por tu actividad en ObraMap.", "Configurar avisos por correo"),
    "en": (
        "ObraMap Barcelona · You receive this email because of your activity on ObraMap.",
        "Manage email notifications",
    ),
    "ru": ("ObraMap Barcelona · Вы получили это письмо из-за активности в ObraMap.", "Настроить уведомления по почте"),
    "ca": ("ObraMap Barcelona · Reps aquest correu per la teva activitat a ObraMap.", "Configurar avisos per correu"),
}

_HI = {"es": "Hola {name},", "en": "Hi {name},", "ru": "Здравствуйте, {name}!", "ca": "Hola {name},"}


def _btn(path: str, label: str) -> str:
    return (
        f'<p style="margin:20px 0"><a href="{settings.public_origin}{path}" style="display:inline-block;'
        f"background:#f5a623;color:#000;padding:11px 20px;border-radius:10px;text-decoration:none;"
        f'font-weight:600">{e(label)}</a></p>'
    )


def _layout(title: str, body: str, lang: str = "es") -> str:
    lang = _norm_lang(lang)
    link = settings.public_origin + SETTINGS_PATH
    foot, cfg = _FOOTER[lang]
    return f"""<!doctype html><html lang="{lang}"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{e(title)}</title></head>
<body style="margin:0;background:#0f0f0f">
<div style="background:#0f0f0f;padding:24px 12px;font-family:Inter,Arial,sans-serif;color:#f0ede8;line-height:1.55">
<div style="max-width:520px;margin:0 auto;background:#1a1a1a;border:1px solid #2e2e2e;border-radius:12px;padding:24px">
<div style="font-family:Syne,Arial,sans-serif;font-weight:800;font-size:22px;margin-bottom:18px">Obra<span style="color:#f5a623">Map</span></div>
<h2 style="font-size:17px;margin:0 0 12px;color:#f0ede8">{e(title)}</h2>{body}
<hr style="border:0;border-top:1px solid #2e2e2e;margin:24px 0 12px">
<p style="color:#888;font-size:12px;margin:0">{e(foot)}
<a href="{link}" style="color:#f5a623">{e(cfg)}</a></p></div></div></body></html>"""


def _text(title: str, body_text: str, lang: str = "es") -> str:
    lang = _norm_lang(lang)
    foot, cfg = _FOOTER[lang]
    return f"ObraMap\n\n{title}\n\n{body_text}\n\n--\n{foot}\n{cfg}: {settings.public_origin}{SETTINGS_PATH}\n"


def _send(
    to: str,
    subject: str,
    paragraphs: list[str],
    button: tuple[str, str] | None = None,
    quote: str | None = None,
    *,
    lang: str = "es",
) -> None:
    lang = _norm_lang(lang)
    html = "".join(f"<p>{e(p)}</p>" for p in paragraphs)
    text = "\n\n".join(paragraphs)
    if quote:
        html += (
            '<blockquote style="border-left:3px solid #f5a623;margin:0 0 12px;padding:6px 12px;color:#ccc">'
            f"{e(quote)}</blockquote>"
        )
        text += f"\n\n> {quote}"
    if button:
        html += _btn(*button)
        text += f"\n\n{button[1]}: {settings.public_origin}{button[0]}"
    send_email(to, subject, _layout(subject, html, lang), _text(subject, text, lang))


def _hi(lang: str, name: str) -> str:
    return _HI[_norm_lang(lang)].format(name=name)


# ── account ──
def welcome(to: str, name: str, role: str, lang: str = "es") -> None:
    l = _norm_lang(lang)
    t = {
        "es": (
            "Tu cuenta de ObraMap está lista",
            "Publica tu obra en el mapa y recibe presupuestos de profesionales cercanos."
            if role == "client"
            else "Completa tu perfil y envía presupuestos a las obras cercanas.",
            "Hemos creado tu cuenta en ObraMap con este correo. {what}",
            "Si no has sido tú, responde a este correo y la eliminaremos.",
            "Ir a ObraMap",
        ),
        "en": (
            "Your ObraMap account is ready",
            "Post your job on the map and receive estimates from nearby professionals."
            if role == "client"
            else "Complete your profile and send estimates to nearby jobs.",
            "We created your ObraMap account with this email. {what}",
            "If this wasn't you, reply to this email and we will delete it.",
            "Go to ObraMap",
        ),
        "ru": (
            "Ваш аккаунт ObraMap готов",
            "Публикуйте заказы на карте и получайте предложения от мастеров рядом."
            if role == "client"
            else "Заполните профиль и отправляйте предложения по ближайшим заказам.",
            "Мы создали ваш аккаунт ObraMap с этой почтой. {what}",
            "Если это были не вы, ответьте на это письмо и мы удалим аккаунт.",
            "Перейти в ObraMap",
        ),
        "ca": (
            "El teu compte d'ObraMap està llest",
            "Publica la teva obra al mapa i rep pressupostos de professionals propers."
            if role == "client"
            else "Completa el teu perfil i envia pressupostos a les obres properes.",
            "Hem creat el teu compte a ObraMap amb aquest correu. {what}",
            "Si no has estat tu, respon a aquest correu i l'eliminarem.",
            "Anar a ObraMap",
        ),
    }[l]
    _send(to, t[0], [_hi(l, name), t[2].format(what=t[1]), t[3]], ("/", t[4]), lang=l)


def verify_email(to: str, name: str, role: str, link: str, hours: int, lang: str = "es") -> None:
    l = _norm_lang(lang)
    t = {
        "es": (
            "Confirma tu email en ObraMap",
            "publicar obras y escribir a profesionales"
            if role == "client"
            else "enviar presupuestos y escribir a clientes",
            "Gracias por crear tu cuenta en ObraMap. Confirma que este correo es tuyo para poder {what}.",
            f"El enlace funciona una sola vez y caduca en {hours} horas. Si no has creado una cuenta, ignora este correo.",
            "Confirmar mi email",
        ),
        "en": (
            "Confirm your email on ObraMap",
            "post jobs and message professionals" if role == "client" else "send estimates and message clients",
            "Thanks for creating your ObraMap account. Confirm this email belongs to you so you can {what}.",
            f"This one-time link expires in {hours} hours. If you didn't sign up, ignore this email.",
            "Confirm my email",
        ),
        "ru": (
            "Подтвердите email в ObraMap",
            "публиковать заказы и писать мастерам" if role == "client" else "отправлять предложения и писать клиентам",
            "Спасибо за регистрацию в ObraMap. Подтвердите вашу почту, чтобы {what}.",
            f"Ссылка одноразовая и действует {hours} ч. Если вы не регистрировались, просто проигнорируйте письмо.",
            "Подтвердить email",
        ),
        "ca": (
            "Confirma el teu correu a ObraMap",
            "publicar obres i escriure a professionals"
            if role == "client"
            else "enviar pressupostos i escriure a clients",
            "Gràcies per crear el teu compte a ObraMap. Confirma que aquest correu és teu per poder {what}.",
            f"L'enllaç funciona una sola vegada i caduca en {hours} hores. Si no has creat un compte, ignora aquest correu.",
            "Confirmar el meu correu",
        ),
    }[l]
    _send(to, t[0], [_hi(l, name), t[2].format(what=t[1]), t[3]], (link, t[4]), lang=l)


def confirm_new_email(to: str, name: str, link: str, hours: int, lang: str = "es") -> None:
    l = _norm_lang(lang)
    t = {
        "es": (
            "Confirma tu nuevo email en ObraMap",
            "Has pedido usar este correo en tu cuenta de ObraMap. Hasta que lo confirmes seguirás usando el anterior.",
            f"El enlace funciona una sola vez y caduca en {hours} horas. Si no lo has pedido tú, ignora este correo.",
            "Confirmar nuevo email",
        ),
        "en": (
            "Confirm your new email on ObraMap",
            "You requested to use this email on your ObraMap account. Until confirmed, your previous email remains active.",
            f"This one-time link expires in {hours} hours. If you didn't request this, ignore this email.",
            "Confirm new email",
        ),
        "ru": (
            "Подтвердите новый email в ObraMap",
            "Вы запросили смену почты в вашем аккаунте ObraMap. До подтверждения продолжает действовать старая почта.",
            f"Ссылка одноразовая и действует {hours} ч. Если это были не вы, проигнорируйте письмо.",
            "Подтвердить новый email",
        ),
        "ca": (
            "Confirma el teu nou correu a ObraMap",
            "Has demanat fer servir aquest correu al teu compte d'ObraMap. Fins que el confirmis continuaràs fent servir l'anterior.",
            f"L'enllaç funciona una sola vegada i caduca en {hours} hores. Si no ho has demanat tu, ignora aquest correu.",
            "Confirmar nou correu",
        ),
    }[l]
    _send(to, t[0], [_hi(l, name), t[1], t[2]], (link, t[3]), lang=l)


def email_change_requested(to: str, name: str, new_email: str, lang: str = "es") -> None:
    l = _norm_lang(lang)
    t = {
        "es": (
            "Cambio de email solicitado en ObraMap",
            f"Se ha pedido cambiar el email de tu cuenta a {new_email}. El cambio solo se hará si se confirma desde esa dirección.",
            "Si no has sido tú, entra en ObraMap, cancela el cambio en «Mi cuenta» y cambia tu contraseña.",
            "Ir a Mi cuenta",
        ),
        "en": (
            "Email change requested on ObraMap",
            f"A request was made to change your account email to {new_email}. It will only take effect once confirmed from that address.",
            "If this wasn't you, sign in to ObraMap, cancel the change in «My account» and change your password.",
            "Go to My account",
        ),
        "ru": (
            "Запрошена смена email в ObraMap",
            f"Поступил запрос на смену почты вашего аккаунта на {new_email}. Изменение вступит в силу только после подтверждения с нового адреса.",
            "Если это были не вы, войдите в ObraMap, отмените смену в «Мой аккаунт» и смените пароль.",
            "Перейти в Мой аккаунт",
        ),
        "ca": (
            "Canvi de correu sol·licitat a ObraMap",
            f"S'ha demanat canviar el correu del teu compte a {new_email}. El canvi només es farà si es confirma des d'aquella adreça.",
            "Si no has estat tu, entra a ObraMap, cancel·la el canvi a «El meu compte» i canvia la contrasenya.",
            "Anar al meu compte",
        ),
    }[l]
    _send(to, t[0], [_hi(l, name), t[1], t[2]], (SETTINGS_PATH, t[3]), lang=l)


def email_changed(to: str, name: str, new_email: str, lang: str = "es") -> None:
    l = _norm_lang(lang)
    t = {
        "es": (
            "El email de tu cuenta de ObraMap ha cambiado",
            f"Tu cuenta usa ahora {new_email}. A esta dirección ya no enviaremos avisos.",
            "Si no has sido tú, responde a este correo enseguida.",
        ),
        "en": (
            "Your ObraMap account email has changed",
            f"Your account now uses {new_email}. We will no longer send notifications to this address.",
            "If this wasn't you, reply to this email immediately.",
        ),
        "ru": (
            "Email вашего аккаунта ObraMap изменён",
            f"Теперь к вашему аккаунту привязана почта {new_email}. Уведомления на этот адрес больше не будут приходить.",
            "Если это были не вы, срочно ответьте на это письмо.",
        ),
        "ca": (
            "El correu del teu compte d'ObraMap ha canviat",
            f"El teu compte fa servir ara {new_email}. A aquesta adreça ja no enviarem avisos.",
            "Si no has estat tu, respon a aquest correu de seguida.",
        ),
    }[l]
    _send(to, t[0], [_hi(l, name), t[1], t[2]], lang=l)


def register_attempt(to: str, name: str, *, verified: bool, lang: str = "es") -> None:
    l = _norm_lang(lang)
    t = {
        "es": (
            "Alguien intentó registrarse con tu email en ObraMap",
            "Ya tienes una cuenta en ObraMap con este correo; tu cuenta sigue segura."
            if verified
            else "Existe una cuenta pendiente de confirmar con este correo. Si fuiste tú, confirma el enlace anterior o usa «¿Olvidaste tu contraseña?».",
            "Alguien ha intentado crear una cuenta en ObraMap usando esta dirección de correo. {d}",
            "Si no has sido tú, puedes ignorar este mensaje.",
            "Ir a ObraMap",
        ),
        "en": (
            "Someone tried to sign up with your email on ObraMap",
            "You already have an ObraMap account with this email; your account remains safe."
            if verified
            else "There is an unconfirmed account with this email. If it was you, confirm the previous link or use «Forgot password?».",
            "Someone tried to create an ObraMap account using this email address. {d}",
            "If this wasn't you, you can ignore this message.",
            "Go to ObraMap",
        ),
        "ru": (
            "Попытка регистрации с вашим email в ObraMap",
            "У вас уже есть аккаунт ObraMap с этой почтой; ваш аккаунт в безопасности."
            if verified
            else "С этой почтой есть неподтверждённый аккаунт. Если это вы, перейдите по предыдущей ссылке или воспользуйтесь «Забыли пароль?».",
            "Кто-то попытался создать аккаунт ObraMap с вашим адресом почты. {d}",
            "Если это были не вы, просто проигнорируйте это письмо.",
            "Перейти в ObraMap",
        ),
        "ca": (
            "Algú ha intentat registrar-se amb el teu correu a ObraMap",
            "Ja tens un compte a ObraMap amb aquest correu; el teu compte continua segur."
            if verified
            else "Hi ha un compte pendent de confirmar amb aquest correu. Si vas ser tu, confirma l'enllaç anterior o fes servir «Has oblidat la contrasenya?».",
            "Algú ha intentat crear un compte a ObraMap amb aquesta adreça de correu. {d}",
            "Si no has estat tu, pots ignorar aquest missatge.",
            "Anar a ObraMap",
        ),
    }[l]
    _send(to, t[0], [_hi(l, name), t[2].format(d=t[1]), t[3]], ("/", t[4]), lang=l)


def password_reset(to: str, name: str, link: str, hours: int, lang: str = "es") -> None:
    l = _norm_lang(lang)
    t = {
        "es": (
            "Restablece tu contraseña en ObraMap",
            "Hemos recibido una solicitud para cambiar la contraseña de tu cuenta de ObraMap.",
            f"El enlace funciona una sola vez y caduca en {'1 hora' if hours == 1 else f'{hours} horas'}. Si no lo has pedido tú, ignora este correo.",
            "Elegir nueva contraseña",
        ),
        "en": (
            "Reset your ObraMap password",
            "We received a request to reset the password for your ObraMap account.",
            f"This one-time link expires in {'1 hour' if hours == 1 else f'{hours} hours'}. If you didn't request this, ignore this email.",
            "Choose a new password",
        ),
        "ru": (
            "Сброс пароля в ObraMap",
            "Мы получили запрос на смену пароля вашего аккаунта ObraMap.",
            f"Ссылка одноразовая и действует {hours} ч. Если вы не запрашивали сброс, проигнорируйте письмо.",
            "Задать новый пароль",
        ),
        "ca": (
            "Restableix la teva contrasenya a ObraMap",
            "Hem rebut una sol·licitud per canviar la contrasenya del teu compte d'ObraMap.",
            f"L'enllaç funciona una sola vegada i caduca en {'1 hora' if hours == 1 else f'{hours} hores'}. Si no ho has demanat tu, ignora aquest correu.",
            "Triar nova contrasenya",
        ),
    }[l]
    _send(to, t[0], [_hi(l, name), t[1], t[2]], (link, t[3]), lang=l)


def password_changed(to: str, name: str, lang: str = "es") -> None:
    l = _norm_lang(lang)
    t = {
        "es": (
            "Tu contraseña de ObraMap ha cambiado",
            "La contraseña de tu cuenta de ObraMap se ha actualizado y se han cerrado todas las sesiones anteriores.",
            "Si no has sido tú, restablece tu contraseña de nuevo o responde a este correo enseguida.",
            "Ir a ObraMap",
        ),
        "en": (
            "Your ObraMap password has changed",
            "Your ObraMap account password was updated and all previous sessions were signed out.",
            "If this wasn't you, reset your password again or reply to this email immediately.",
            "Go to ObraMap",
        ),
        "ru": (
            "Пароль вашего аккаунта ObraMap изменён",
            "Пароль вашего аккаунта ObraMap обновлён, все предыдущие сессии завершены.",
            "Если это были не вы, срочно сбросьте пароль снова или ответьте на это письмо.",
            "Перейти в ObraMap",
        ),
        "ca": (
            "La teva contrasenya d'ObraMap ha canviat",
            "La contrasenya del teu compte d'ObraMap s'ha actualitzat i s'han tancat totes les sessions anteriors.",
            "Si no has estat tu, restableix la contrasenya de nou o respon a aquest correu de seguida.",
            "Anar a ObraMap",
        ),
    }[l]
    _send(to, t[0], [_hi(l, name), t[1], t[2]], ("/", t[3]), lang=l)


# ── chat + proposals (notify_messages) ──
def new_message(
    to: str, name: str, from_name: str, preview: str, conversation_id: int, lang: str = "es", kind: str = "text"
) -> None:
    l = _norm_lang(lang)
    preview = _PREVIEW[kind][l] if kind in _PREVIEW else preview
    t = {
        "es": (f"Nuevo mensaje de {from_name}", f"{from_name} te ha escrito en ObraMap:", "Responder"),
        "en": (f"New message from {from_name}", f"{from_name} sent you a message on ObraMap:", "Reply"),
        "ru": (f"Новое сообщение от {from_name}", f"{from_name} написал(а) вам в ObraMap:", "Ответить"),
        "ca": (f"Nou missatge de {from_name}", f"{from_name} t'ha escrit a ObraMap:", "Respondre"),
    }[l]
    _send(to, t[0], [_hi(l, name), t[1]], (f"/messages.html?c={conversation_id}", t[2]), quote=preview, lang=l)


def new_quote(
    to: str, client_name: str, job_title: str, pro_name: str, price_cents: int, job_id: int, lang: str = "es"
) -> None:
    l = _norm_lang(lang)
    p = eur(price_cents, l)
    t = {
        "es": (
            f"Nuevo presupuesto para «{job_title}»",
            f"{pro_name} te ha enviado un presupuesto de {p} para «{job_title}».",
            "Ver presupuestos",
        ),
        "en": (
            f"New estimate for «{job_title}»",
            f"{pro_name} sent you an estimate of {p} for «{job_title}».",
            "View estimates",
        ),
        "ru": (
            f"Новое предложение для «{job_title}»",
            f"{pro_name} отправил(а) предложение на {p} для заказа «{job_title}».",
            "Смотреть предложения",
        ),
        "ca": (
            f"Nou pressupost per a «{job_title}»",
            f"{pro_name} t'ha enviat un pressupost de {p} per a «{job_title}».",
            "Veure pressupostos",
        ),
    }[l]
    _send(to, t[0], [_hi(l, client_name), t[1]], (f"/dashboard.html#job-{job_id}", t[2]), lang=l)


def quote_accepted(to: str, pro_name: str, job_title: str, price_cents: int, lang: str = "es") -> None:
    l = _norm_lang(lang)
    p = eur(price_cents, l)
    t = {
        "es": (
            f"¡Tu presupuesto para «{job_title}» ha sido aceptado!",
            f"El cliente ha aceptado tu presupuesto de {p}. Podéis coordinar los detalles y el pago directamente por el chat.",
            "Ir a mis mensajes",
        ),
        "en": (
            f"Your estimate for «{job_title}» was accepted!",
            f"The client accepted your estimate of {p}. You can coordinate details and payment directly in the chat.",
            "Go to my messages",
        ),
        "ru": (
            f"Ваше предложение для «{job_title}» принято!",
            f"Клиент принял ваше предложение на {p}. Вы можете обсудить детали и оплату напрямую в чате.",
            "Перейти к сообщениям",
        ),
        "ca": (
            f"El teu pressupost per a «{job_title}» ha estat acceptat!",
            f"El client ha acceptat el teu pressupost de {p}. Podeu coordinar els detalls i el pagament directament pel xat.",
            "Anar als meus missatges",
        ),
    }[l]
    _send(to, t[0], [_hi(l, pro_name), t[1]], ("/messages.html", t[2]), lang=l)


def quote_rejected(to: str, pro_name: str, job_title: str, lang: str = "es") -> None:
    l = _norm_lang(lang)
    t = {
        "es": (
            f"Presupuesto no seleccionado: «{job_title}»",
            f"El cliente ha elegido otro presupuesto para «{job_title}». ¡Hay más obras esperándote en el mapa!",
            "Ver obras",
        ),
        "en": (
            f"Estimate not selected: «{job_title}»",
            f"The client chose another estimate for «{job_title}». More jobs are waiting for you on the map!",
            "View jobs",
        ),
        "ru": (
            f"Предложение не выбрано: «{job_title}»",
            f"Клиент выбрал другое предложение для «{job_title}». На карте есть другие заказы!",
            "Смотреть заказы",
        ),
        "ca": (
            f"Pressupost no seleccionat: «{job_title}»",
            f"El client ha triat un altre pressupost per a «{job_title}». Hi ha més obres esperant-te al mapa!",
            "Veure obres",
        ),
    }[l]
    _send(to, t[0], [_hi(l, pro_name), t[1]], ("/", t[2]), lang=l)


# ── work progress ──
def work_done(to: str, name: str, job_title: str, pro_name: str, lang: str = "es") -> None:
    l = _norm_lang(lang)
    t = {
        "es": (
            f"Trabajo terminado: «{job_title}»",
            f"{pro_name} ha marcado el trabajo como terminado. Revísalo y confírmalo en ObraMap para poder dejar una valoración.",
            "Revisar y confirmar",
        ),
        "en": (
            f"Work finished: «{job_title}»",
            f"{pro_name} marked the job as finished. Review and confirm it on ObraMap so you can leave a review.",
            "Review and confirm",
        ),
        "ru": (
            f"Работа завершена: «{job_title}»",
            f"{pro_name} отметил(а) работу как выполненную. Проверьте и подтвердите её в ObraMap, чтобы оставить отзыв.",
            "Проверить и подтвердить",
        ),
        "ca": (
            f"Feina acabada: «{job_title}»",
            f"{pro_name} ha marcat la feina com a acabada. Revisa-la i confirma-la a ObraMap per poder deixar una valoració.",
            "Revisar i confirmar",
        ),
    }[l]
    _send(to, t[0], [_hi(l, name), t[1]], ("/dashboard.html", t[2]), lang=l)


def work_confirmed(to: str, pro_name: str, job_title: str, lang: str = "es") -> None:
    l = _norm_lang(lang)
    t = {
        "es": (
            f"Obra confirmada: «{job_title}»",
            f"El cliente ha confirmado que el trabajo «{job_title}» está terminado.",
            "Ir a mi panel",
        ),
        "en": (
            f"Job confirmed: «{job_title}»",
            f"The client confirmed that the job «{job_title}» is completed.",
            "Go to my dashboard",
        ),
        "ru": (
            f"Заказ подтверждён: «{job_title}»",
            f"Клиент подтвердил завершение работы «{job_title}».",
            "Перейти в панель",
        ),
        "ca": (
            f"Obra confirmada: «{job_title}»",
            f"El client ha confirmat que la feina «{job_title}» està acabada.",
            "Anar al meu panell",
        ),
    }[l]
    _send(to, t[0], [_hi(l, pro_name), t[1]], ("/dashboard.html", t[2]), lang=l)


def job_cancelled(to: str, pro_name: str, job_title: str, lang: str = "es") -> None:
    l = _norm_lang(lang)
    t = {
        "es": (f"Obra cancelada: «{job_title}»", f"El cliente ha cancelado la obra «{job_title}»."),
        "en": (f"Job cancelled: «{job_title}»", f"The client cancelled the job «{job_title}»."),
        "ru": (f"Заказ отменён: «{job_title}»", f"Клиент отменил заказ «{job_title}»."),
        "ca": (f"Obra cancel·lada: «{job_title}»", f"El client ha cancel·lat l'obra «{job_title}»."),
    }[l]
    _send(to, t[0], [_hi(l, pro_name), t[1]], lang=l)


# ── reminders (notify_reminders) ──
def reminder(to: str, name: str, job_title: str, code: str, params: dict, lang: str = "es") -> None:
    l = _norm_lang(lang)
    fmt = {**params, "price": eur(params["cents"], l)} if "cents" in params else params
    text_ = "⏰ " + _REMIND[code][l].format(**fmt)
    subj = {
        "es": f"Recordatorio: «{job_title}»",
        "en": f"Reminder: «{job_title}»",
        "ru": f"Напоминание: «{job_title}»",
        "ca": f"Recordatori: «{job_title}»",
    }[l]
    btn = {
        "es": "Ir a mis mensajes",
        "en": "Go to my messages",
        "ru": "Перейти к сообщениям",
        "ca": "Anar als meus missatges",
    }[l]
    _send(to, subj, [_hi(l, name), text_], ("/messages.html", btn), lang=l)


# ── moderation (always sent) ──
def user_warning(to: str, name: str, count: int, reason: str, comment: str, lang: str = "es") -> None:
    l = _norm_lang(lang)
    why = reason_label(reason, l)
    t = {
        "es": (
            f"Advertencia {count} de 3 en ObraMap",
            f"Has recibido una advertencia ({count} de 3) en tu cuenta de ObraMap por el motivo: {why}.",
            "Al acumular 3 advertencias, tu cuenta será suspendida de forma permanente.",
            "Ir a ObraMap",
        ),
        "en": (
            f"Warning {count} of 3 on ObraMap",
            f"You received a warning ({count} of 3) on your ObraMap account for: {why}.",
            "Accumulating 3 warnings results in a permanent account suspension.",
            "Go to ObraMap",
        ),
        "ru": (
            f"Предупреждение {count} из 3 в ObraMap",
            f"Вы получили предупреждение ({count} из 3) в аккаунте ObraMap по причине: {why}.",
            "При получении 3 предупреждений аккаунт будет заблокирован навсегда.",
            "Перейти в ObraMap",
        ),
        "ca": (
            f"Advertència {count} de 3 a ObraMap",
            f"Has rebut una advertència ({count} de 3) al teu compte d'ObraMap pel motiu: {why}.",
            "En acumular 3 advertències, el teu compte se suspendrà de manera permanent.",
            "Anar a ObraMap",
        ),
    }[l]
    _send(to, t[0], [_hi(l, name), t[1], t[2]], ("/", t[3]), quote=comment[:1000], lang=l)


def user_banned(to: str, name: str, reason: str, comment: str, lang: str = "es") -> None:
    l = _norm_lang(lang)
    reason = f"{reason_label(reason, l)}: {comment}"
    t = {
        "es": (
            "Tu cuenta de ObraMap ha sido suspendida",
            "Tu cuenta en ObraMap ha sido suspendida de forma permanente por incumplir las normas de la plataforma.",
            "Todas tus sesiones se han cerrado y tus anuncios o perfil ya no son visibles.",
        ),
        "en": (
            "Your ObraMap account has been suspended",
            "Your ObraMap account has been permanently suspended for violating the platform rules.",
            "All your sessions have been closed and your listings or profile are no longer visible.",
        ),
        "ru": (
            "Ваш аккаунт ObraMap заблокирован",
            "Ваш аккаунт в ObraMap заблокирован навсегда за нарушение правил платформы.",
            "Все ваши сессии завершены, а объявления и профиль скрыты.",
        ),
        "ca": (
            "El teu compte d'ObraMap ha estat suspès",
            "El teu compte a ObraMap ha estat suspès de manera permanent per incomplir les normes de la plataforma.",
            "Totes les teves sessions s'han tancat i els teus anuncis o perfil ja no són visibles.",
        ),
    }[l]
    _send(to, t[0], [_hi(l, name), t[1], t[2]], quote=reason[:1000], lang=l)


def user_unbanned(to: str, name: str, lang: str = "es") -> None:
    l = _norm_lang(lang)
    t = {
        "es": (
            "Tu cuenta de ObraMap ha sido reactivada",
            "Hemos levantado la suspensión de tu cuenta en ObraMap. Ya puedes volver a iniciar sesión.",
            "Ir a ObraMap",
        ),
        "en": (
            "Your ObraMap account has been reactivated",
            "We have lifted the suspension on your ObraMap account. You can sign in again.",
            "Go to ObraMap",
        ),
        "ru": (
            "Ваш аккаунт ObraMap восстановлен",
            "Блокировка вашего аккаунта ObraMap снята. Вы снова можете войти.",
            "Перейти в ObraMap",
        ),
        "ca": (
            "El teu compte d'ObraMap ha estat reactivat",
            "Hem aixecat la suspensió del teu compte a ObraMap. Ja pots tornar a iniciar sessió.",
            "Anar a ObraMap",
        ),
    }[l]
    _send(to, t[0], [_hi(l, name), t[1]], ("/", t[2]), lang=l)
