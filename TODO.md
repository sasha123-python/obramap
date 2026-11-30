# ObraMap 2.0 — що лишилось (по пріоритету)

Сайт: https://obramap.eu · сервер `ssh obramap` · деталі в README → «Продакшн».

✅ 30.11 (`feat/free-platform`): ObraMap перейшов на безкоштовну модель — повністю видалено Stripe, оплати, комісію, мінімум 20 € і платіжні таблиці (міграція `0015`); угода в чаті працює без грошей (`Presupuesto` → `Aceptar`/`Rechazar` → `Trabajo terminado` → `Confirmar` → відгук); юридичні сторінки оновлено; адмінку `/admin.html` перероблено на «Denuncias y sanciones» (скарги з профілю/чату/оголошення, 1–2 попередження з листом і банером, автобан на 3-му, прямий бан/розбан з підтвердженням, відкликання HTTP+WS сесій, приховування оголошень і профілю, блокування повторної реєстрації, незмінний журнал).
✅ 30.11 (`feat/domain`): власний домен `https://obramap.eu` (Caddyfile, Let's Encrypt, 301 з `www` і `sslip.io`), Google OAuth оновлено, Brevo домен `obramap.eu` підтверджено (DKIM + DMARC, відправник `noreply@obramap.eu`), пересилка `info@obramap.eu` → Gmail.
✅ 30.11 (`fix/security-ux`): довіра до `X-Forwarded-For` тільки від Caddy (`TRUSTED_PROXIES`), нейтральні відповіді логіну/реєстрації/«Reenviar», перезапис непідтверджених акаунтів старше 24 год + лист власнику, відновлення пароля «¿Olvidaste tu contraseña?» (токен 1 год, відкликання всіх сесій).
✅ 29.11: банер cookies (RGPD/LSSI/AEPD) і журнал згод, self-host шрифтів і Leaflet, згода з Términos при реєстрації, «Recordarme», «Mi cuenta» (експорт JSON, видалення акаунта, сповіщення, вихід з усіх сесій), відкликання JWT (HTTP + WebSocket), CSP + заголовки, підтвердження email, пошта через Brevo API.

## Високий пріоритет — до запуску для справжніх людей
1. **Видалити вебхуки в Stripe Dashboard** (обидва endpoint-и на `https://obramap.eu/api/stripe/webhook` у test mode — вручну власником).
2. **Перевести Google OAuth з «Testing» у «In production»** (Google Cloud Console → Google Auth Platform → Audience → Publish app), щоб входити могли не лише тестові користувачі.
3. **Налаштувати UptimeRobot** на `https://obramap.eu/api/health` (keyword `"db":"ok"`).
4. **Юридичні сторінки:** вписати реквізити власника (`[NIF]`, адреса) і показати юристу.
5. **Адмін-акаунт на проді:** `ADMIN_EMAILS` у серверному `.env` ✅ — переконатись, що акаунт з цією адресою зареєстровано й підтверджено через лист.

## Далі
6. **Resend** як альтернатива Brevo (за потреби) — достатньо додати провайдер у `services/email.py`.
7. **Повторний вхід через Google** як підтвердження видалення для Google-акаунтів (зараз — слово «ELIMINAR» у живій сесії).

## Технічний борг (відомі обмеження)
- *(Низький пріоритет)* CSP дозволяє `style-src 'unsafe-inline'` (атрибути style у шаблонах і Leaflet). Скрипти — тільки `'self'`.
- Системні повідомлення від worker не приходять через WebSocket одразу (хаб живе в процесі `api`).
