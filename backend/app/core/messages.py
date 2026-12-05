"""Stable codes for every user-facing backend message.

The API keeps the Spanish text in `detail` (logs, tests, old clients) and adds `code` (+ `params`), so the
frontend shows the text from frontend/i18n/<lang>.json → errors.<code> in the visitor's language.
System chat messages store `meta = {"sys": code, "p": params}`; the frontend renders them from sys.<code>.
tests/test_i18n.py fails if a raised Spanish message is missing here or a code is missing in a dictionary."""
import re

# code → Spanish text exactly as raised ({name} = variable part)
ERRORS: dict[str, str] = {
    "role_forbidden": "Acción no permitida para tu rol",
    "warning_not_found": "Advertencia no encontrada",
    "conversation_not_found": "Conversación no encontrada",
    "pro_profile_required_quote": "Crea tu perfil de profesional antes de enviar presupuestos",
    "pro_profile_required_chat": "Crea tu perfil de profesional para escribir a clientes",
    "pro_profile_required_contacts": "Crea tu perfil de profesional para ver contactos",
    "pro_profile_required": "Crea tu perfil de profesional primero",
    "terms_required": "Debes confirmar que tienes 18 años o más y aceptar los Términos y la Política de privacidad",
    "too_many_attempts": "Demasiados intentos. Inténtalo más tarde.",
    "report_not_found": "Denuncia no encontrada",
    "link_expired": "El enlace ha caducado.",
    "link_expired_new": "El enlace ha caducado. Solicita uno nuevo.",
    "link_invalid": "El enlace no es válido o ya se ha usado.",
    "message_empty": "El mensaje está vacío",
    "name_too_short": "El nombre es demasiado corto",
    "text_empty": "El texto está vacío",
    "bad_credentials": "Email o contraseña incorrectos",
    "same_email": "Ese ya es tu email",
    "warning_already_removed": "Esta advertencia ya fue retirada",
    "conversation_blocked": "Esta conversación está bloqueada",
    "conversation_no_job": "Esta conversación no está vinculada a una obra",
    "conversation_already_blocked": "Esta conversación ya está bloqueada",
    "account_banned_register": "Esta cuenta ha sido suspendida permanentemente y no puede volver a registrarse.",
    "report_closed": "Esta denuncia ya está cerrada",
    "job_no_accepted_quote": "Esta obra no tiene un presupuesto aceptado",
    "job_no_hired_pro": "Esta obra no tiene un profesional contratado",
    "request_already_answered": "Este encargo ya está respondido",
    "email_change_link_invalid": "Este enlace ya no es válido: el cambio de email se canceló o se pidió otro.",
    "quote_not_pending": "Este presupuesto ya no está pendiente",
    "quote_not_acceptable": "Este presupuesto ya no se puede aceptar",
    "user_not_banned": "Este usuario no está baneado",
    "user_already_banned": "Este usuario ya está baneado",
    "report_reason_short": "Explica el motivo (mínimo 5 caracteres)",
    "contractor_missing": "Falta el profesional",
    "job_missing": "Falta la obra",
    "photo_not_found": "Foto no encontrada",
    "resend_daily_limit": "Has pedido demasiados enlaces hoy. Inténtalo mañana.",
    "login_to_resend": "Inicia sesión para pedir un enlace nuevo",
    "current_password_wrong": "La contraseña actual no es correcta",
    "password_wrong": "La contraseña no es correcta",
    "photo_too_big": "La foto supera 5 MB",
    "job_not_in_progress": "La obra no está en curso",
    "job_taken": "La obra ya está asignada a otro profesional",
    "job_in_progress_no_delete": "La obra ya está en curso y no se puede borrar",
    "job_already_done": "La obra ya está marcada como terminada",
    "job_closed_quotes": "La obra ya no acepta presupuestos",
    "job_not_open": "La obra ya no está abierta",
    "job_not_active": "La obra ya no está activa",
    "location_outside_bcn": "La ubicación debe estar en el área de Barcelona",
    "photo_list_invalid": "Lista de fotos no válida",
    "not_authenticated": "No autenticado",
    "not_assigned_pro": "No eres el profesional asignado a esta obra",
    "not_your_job": "No es tu obra",
    "no_self_warn_ban": "No puedes advertirte ni banearte a ti mismo",
    "no_self_ban": "No puedes banearte a ti mismo",
    "role_change_blocked": "No puedes cambiar de rol con obras o presupuestos existentes",
    "no_self_report": "No puedes denunciarte a ti mismo",
    "cannot_write_user": "No puedes escribir a este usuario",
    "no_quote_own_job": "No puedes ofertar en tu propia obra",
    "not_found": "Not Found",
    "job_not_found": "Obra no encontrada",
    "profile_not_found": "Perfil no encontrado",
    "template_not_found": "Plantilla no encontrada",
    "review_after_complete": "Podrás valorar cuando la obra esté completada",
    "quote_not_found": "Presupuesto no encontrado",
    "contractor_not_found": "Profesional no encontrado",
    "request_declined": "Rechazaste este encargo",
    "answer_one": "Responde al menos un dato",
    "reply_not_found": "Respuesta no encontrada",
    "geo_unavailable": "Servicio de direcciones no disponible",
    "request_not_found": "Solicitud no encontrada",
    "review_only_client": "Solo el cliente de la obra puede valorarla",
    "answer_only_client": "Solo el cliente puede responder",
    "quote_only_pro": "Solo el profesional puede enviar presupuestos",
    "info_only_pro": "Solo el profesional puede pedir detalles",
    "request_only_pro": "Solo el profesional puede responder al encargo",
    "photo_type": "Solo fotos JPG, PNG o WEBP",
    "fav_only_clients": "Solo los clientes pueden guardar profesionales",
    "fav_only_pros": "Solo los profesionales pueden guardar obras",
    "admin_only": "Solo para administradores de ObraMap",
    "unblock_only_blocker": "Solo quien bloqueó puede desbloquear",
    "cancel_only_in_progress": "Solo se pueden cancelar obras en curso",
    "edit_only_open": "Solo se pueden editar obras abiertas",
    "withdraw_only_pending": "Solo se pueden retirar presupuestos pendientes",
    "account_banned": "Tu cuenta ha sido suspendida permanentemente por incumplir las normas de ObraMap.",
    "email_unverified": "Confirma tu email para continuar. Te hemos enviado un enlace; puedes pedir otro desde el aviso de arriba.",
    "user_not_found": "Usuario no encontrado",
    "cookie_policy_outdated": "Versión de la política de cookies desactualizada",
    "quote_already_sent": "Ya enviaste un presupuesto para esta obra",
    "email_taken_other": "Ya existe otra cuenta con este email.",
    "email_taken": "Ya existe una cuenta con este email",
    "info_already_answered": "Ya respondiste a esta solicitud",
    "review_exists": "Ya valoraste esta obra",
    "latlng_pair": "lat y lng van juntos",
    # Google popup (api/google.py → postMessage)
    "google_unavailable": "El inicio de sesión con Google no está disponible ahora mismo. Entra con tu email y contraseña.",
    "google_incomplete": "Google no completó el inicio de sesión",
    "google_email_unverified": "Email no verificado por Google",
    "google_no_account": "Aún no tienes cuenta. Ve a «Crear cuenta», confirma que tienes 18 años o más, acepta los "
                         "Términos y la Política de privacidad y vuelve a pulsar Google.",
    "google_link_failed": "No se pudo vincular este email con Google. Si es tu correo, recupera el acceso con "
                          "«¿Olvidaste tu contraseña?».",
    "account_disabled": "Cuenta desactivada",
    "server_error": "Error del servidor. Inténtalo de nuevo.",
    "confirm_word": "Escribe {word} para confirmar",
    "resend_wait": "Espera {wait} s antes de pedir otro enlace.",
    "job_photos_user_limit": "Has alcanzado el límite de {n} fotos",
    "pro_photos_max": "Máximo {n} fotos",
    "replies_max": "Máximo {n} respuestas rápidas",
    "templates_max": "Máximo {n} plantillas",
    "job_photos_max": "Máximo {n} fotos por obra",
    "field_null": "{f} no puede ser null",
}

# System chat messages: code → Spanish text stored in messages.body ({price} = formatted `cents` param)
SYSTEM: dict[str, str] = {
    "work_done": "🔨 {name} ha marcado el trabajo como terminado. "
                 "Confírmalo cuando lo hayas revisado para completar la obra y dejar una valoración.",
    "work_confirmed": "🎉 {name} ha confirmado el trabajo terminado. ¡Ya puede dejar una valoración!",
    "job_cancelled": "✖ {name} ha cancelado la obra.",
    "quote_accepted": "✅ {name} ha aceptado el presupuesto de {price}. "
                      "Acordad los detalles y el pago directamente entre vosotros.",
    "quote_lost": "El cliente ha elegido otro presupuesto para esta obra.",
    "quote_rejected": "✖ {name} ha rechazado el presupuesto de {price}.",
    "request_accepted_job": "🤝 {name} ha aceptado el encargo y te enviará un presupuesto.",
    "request_accepted": "🤝 {name} ha aceptado el encargo.",
    "request_declined": "✖ {name} ha rechazado el encargo.",
    "remind_quote": "⏰ Recordatorio: la propuesta de {name} ({price}) sigue pendiente. "
                    "Acéptala o recházala para que sepa a qué atenerse.",
    "remind_confirm": "⏰ Recordatorio: el profesional marcó el trabajo como terminado. "
                      "Confírmalo en ObraMap cuando esté todo listo para poder dejar una valoración.",
}

# Spanish success texts returned as {"message": …}
MESSAGES: dict[str, str] = {
    "register_sent": "Te hemos enviado un email para confirmar tu cuenta.",
    "resend_sent": "Si hay una confirmación pendiente, hemos enviado un nuevo enlace a tu correo.",
    "reset_sent": "Si existe una cuenta con este email, te hemos enviado un enlace para restablecer la contraseña.",
    "password_updated": "Contraseña actualizada. Ya puedes iniciar sesión.",
}


def ok(code: str) -> dict:
    """Success body: Spanish text + code for the frontend dictionary."""
    return {"message": MESSAGES[code], "code": code}


def _pattern(tpl: str) -> re.Pattern:
    parts = re.split(r"\{(\w+)\}", tpl)  # literal, name, literal, name, …
    rx = "".join(re.escape(p) if i % 2 == 0 else f"(?P<{p}>.+?)" for i, p in enumerate(parts))
    return re.compile(rx)


_EXACT = {v: k for k, v in ERRORS.items() if "{" not in v}
_PATTERNS = [(k, _pattern(v)) for k, v in ERRORS.items() if "{" in v]


def error_code(text: str) -> tuple[str | None, dict]:
    """Spanish message → (code, params); (None, {}) for text that has no code (never user-facing)."""
    if text in _EXACT:
        return _EXACT[text], {}
    for code, rx in _PATTERNS:
        m = rx.fullmatch(text)
        if m:
            return code, m.groupdict()
    return None, {}
