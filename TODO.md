# ObraMap 2.0 — що лишилось (по пріоритету)

Сайт: https://obramap.eu · сервер `ssh obramap` · деталі в README → «Продакшн».

✅ 30.11 (`feat/domain`): власний домен `https://obramap.eu` (Caddyfile, Let's Encrypt, 301 з `www` і `sslip.io`), Google OAuth оновлено, Stripe вебхуки (platform + connect) на `obramap.eu`, Brevo домен `obramap.eu` підтверджено (DKIM + DMARC, відправник `noreply@obramap.eu`), пересилка `info@obramap.eu` → Gmail.
✅ 30.11 (`fix/security-ux`): довіра до `X-Forwarded-For` тільки від Caddy (`TRUSTED_PROXIES`), нейтральні відповіді логіну/реєстрації/«Reenviar» (без 423 і 409), перезапис непідтверджених акаунтів старше 24 год + лист власнику, модалка для причини спору замість `prompt()`, відновлення пароля «¿Olvidaste tu contraseña?» (токен 1 год, відкликання всіх сесій). **252 pytest + 22 E2E** — [docs/PROGRESS.md](docs/PROGRESS.md).
✅ 29.11 (вечір): банер cookies (RGPD/LSSI/AEPD) і журнал згод, self-host шрифтів і Leaflet, згода з Términos при реєстрації, «Recordarme», «Mi cuenta» (експорт JSON, видалення акаунта, сповіщення, вихід з усіх сесій), відкликання JWT (HTTP + WebSocket), CSP + заголовки, автоматичний reversal при програному чарджбеку, пошта через Brevo API. [docs/PAYMENT_TESTS.md](docs/PAYMENT_TESTS.md).
✅ 29.11 (ніч): підтвердження email (одноразові хешовані токени 24 год, обмеження для непідтверджених на HTTP і WebSocket, «Reenviar», зміна email з підтвердженням), адмін-сторінка спорів `admin.html` (внутрішні спори й чарджбеки окремо, точні суми, повторне підтвердження, незмінний журнал, телефон 375 px). Адмін тепер = `ADMIN_EMAILS` + підтверджений email.
✅ Раніше: мінімум 20 €, комісія 10 % (комісію Stripe несе платформа), після «terminada» — лише спір, автопідтвердження на 7-й день.

## Високий пріоритет — до запуску для справжніх людей
1. ~~Підтвердження email і перехоплення непідтвердженого акаунта~~ ✅ (перезапис через 24 год + лист власнику + відновлення пароля).
2. ~~Власний домен `obramap.eu` + Brevo DKIM/DMARC + Google OAuth + Stripe вебхуки~~ ✅. Лишилось:
   - **Перевести Google OAuth з «Testing» у «In production»** (Google Cloud Console → Google Auth Platform → Audience → Publish app), щоб входити могли не лише тестові користувачі.
   - **Налаштувати UptimeRobot** на `https://obramap.eu/api/health` (keyword `"db":"ok"`).
3. **Юридичні сторінки:** вписати реквізити власника (`[NIF]`, адреса) і показати юристу (тексти cookies/privacidad вже описують банер, журнал згод, строки, Brevo, видалення акаунта).
4. **Адмін-акаунт на проді**: `ADMIN_EMAILS` у серверному `.env` ✅ — переконатись, що акаунт з цією адресою зареєстровано й підтверджено через лист. Сторінка `admin.html` ✅.
4a. ~~Відновлення пароля («¿Olvidaste tu contraseña?»)~~ ✅.

## Далі
5. **Resend** як альтернатива Brevo — тільки після домену (на free-плані без підтвердженого домену Resend доставляє лише на власну адресу; 100 листів/день). Достатньо додати провайдер у `services/email.py`.
6. **Stripe live** — після 1–4: KYC платформи, live-вебхуки (11 подій у коді: 10 platform + `account.updated` на Connect), зняти блокування `sk_live_` окремим рішенням.
7. **Повторний вхід через Google** як підтвердження видалення для Google-акаунтів (зараз — слово «ELIMINAR» у живій сесії).

## Технічний борг (відомі обмеження)
- *(Низький пріоритет)* CSP дозволяє `style-src 'unsafe-inline'` (атрибути style у шаблонах і Leaflet). Скрипти — тільки `'self'`. Прибрати inline-стилі з шаблонів → прибрати `'unsafe-inline'`.
- Refund, що падає одразу при створенні (не через `refund.failed`), повторюється з тим самим ключем ідемпотентності.
- Системні повідомлення від worker не приходять через WebSocket одразу (хаб живе в процесі `api`).
- Чарджбек після transfer: якщо на балансі майстра нема грошей, reversal падає → ручна процедура (README).

**Дрібниці:** видалити тестові connected accounts і E2E-роботи в Stripe test mode / dev-базі.
