# ObraMap 2.0

Маркетплейс ремонтних робіт у Барселоні з картою. Клієнти публікують роботи, майстри надсилають пропозиції, оплата йде через Stripe Connect (гроші чекають до завершення, платформа бере комісію). Інтерфейс іспанською.

## Що потрібно

- Windows / macOS / Linux
- Docker Desktop (для PostgreSQL 16 + PostGIS)
- Python 3.12
- Stripe CLI (тільки для тесту оплат)

## Запуск

```powershell
# 1. Налаштування
copy .env.example .env          # і заповни JWT_SECRET (python -c "import secrets; print(secrets.token_hex(32))")

# 2. База (PostGIS у Docker; при першому старті створює obramap і obramap_test)
docker compose up -d

# 3. Backend
cd backend
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\alembic upgrade head
.\.venv\Scripts\python seed.py            # демо-дані (ОЧИЩАЄ dev-базу)
.\.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Відкрий http://localhost:8000. Фронт віддає той самий сервер, тому API, cookie і CORS живуть на одному origin.
Документація API (тільки при `DEBUG=true`): http://localhost:8000/api/docs

**Демо-акаунти** (пароль `Demo1234`): `cliente@demo.es` (клієнт), `pro1@demo.es` … `pro4@demo.es` (майстри).

## Тести

```powershell
cd backend
.\.venv\Scripts\python -m pytest -q
```

Тести працюють з окремою базою `obramap_test`. Stripe і Nominatim у тестах замокані, а вебхуки підписуються справжнім алгоритмом Stripe.

## Оплата (Stripe, тільки test mode)

1. Візьми тестові ключі (Dashboard → Test mode → Developers → API keys) і впиши в `.env`: `STRIPE_SECRET_KEY=sk_test_…`, `STRIPE_PUBLISHABLE_KEY=pk_test_…`. Ключі `sk_live_` застосунок відхиляє.
2. Увімкни Connect у тестовому акаунті.
3. Запусти пересилку вебхуків (`stripe login` не потрібен, CLI бере тестовий ключ з `.env`):
   ```powershell
   $k = (Select-String -Path .env -Pattern '^STRIPE_SECRET_KEY=(.*)').Matches[0].Groups[1].Value
   $ev = "checkout.session.completed,checkout.session.async_payment_succeeded,checkout.session.async_payment_failed,checkout.session.expired,transfer.created,charge.refunded,refund.failed,account.updated,charge.dispute.created,charge.dispute.updated,charge.dispute.closed"
   stripe listen --api-key $k --events $ev --forward-to localhost:8000/api/stripe/webhook --forward-connect-to localhost:8000/api/stripe/webhook
   ```
   Скопіюй `whsec_…` з виводу в `STRIPE_WEBHOOK_SECRET` і перезапусти сервер. Секрет не змінюється між запусками для того самого ключа.
4. Пройди сценарій:
   - майстер у «Mi panel» натискає «Activar cobros» і проходить тестовий онбординг;
   - клієнт приймає пропозицію і натискає «Pagar»;
   - вводить картку `4242 4242 4242 4242`, будь-яку майбутню дату і будь-який CVC;
   - після вебхука платіж стає «reservado»;
   - «Confirmar obra terminada» запускає переказ майстру (сума − `PLATFORM_FEE_PERCENT`%);
   - «Cancelar y reembolsar» повертає гроші клієнту, але тільки поки майстер не позначив роботу «terminada».

Правила угоди:
- **Мінімальна сума** `MIN_PAYMENT_CENTS` (2000 = 20 €), щоб 10% комісії завжди покривали комісію Stripe за картку. Перевіряється при пропозиції, у шаблонах і перед Checkout.
- **Комісія** `fee = amount × PLATFORM_FEE_PERCENT / 100`, округлення half-up до цента (33,33 € → 3,33 €); майстер отримує решту; комісію Stripe несе платформа.
- **Після «terminada»** клієнт не може сам повернути гроші, тільки «⚖️ Abrir disputa». Спір вирішує адмін на **`/admin.html`** (посилання «⚖️ Admin» у меню бачать тільки акаунти з `ADMIN_EMAILS` **з підтвердженим email**): «Devolver al cliente» (повне повернення; після transfer спершу reversal) або «Pagar al profesional» (сума − комісія). Перед дією — модалка з точними сумами, пароль (Google-акаунт: «CONFIRMAR») і обов'язковий коментар; рішення йде обом у чат і листом. Журнал `admin_actions` незмінний (тригер БД). Чарджбеки показані окремо, дії з грошима заблоковані, поки Stripe не закрив спір. API: `/api/admin/disputes`, `/api/admin/disputes/{payment_id}`, `…/messages`, `…/resolve`, `/api/admin/actions`.
- **Автопідтвердження:** нагадування через `REMIND_CONFIRM_HOURS` (72) і `REMIND_CONFIRM_FINAL_HOURS` (144), на `AUTO_CONFIRM_DAYS` (7) — transfer майстру, якщо немає спору. Працює у worker.
- **Чарджбек** (`charge.dispute.*`) → статус `disputed`, повідомлення в чаті, transfer заблоковано; won → назад у `held`, lost → `refunded`.
- **Програний чарджбек після transfer:** вебхук `charge.dispute.closed` (`lost`) сам робить transfer reversal (той самий ключ ідемпотентності, що й у адмінського refund, тож двічі не спрацює). Якщо Stripe відмовив (на балансі майстра нема грошей), у лозі буде `Chargeback lost on payment N: reversal of tr_… failed`. Тоді вручну:
  1. `ssh obramap "cd /opt/obramap && docker compose -f docker-compose.prod.yml logs api | grep 'Chargeback lost'"` — знайди `payment` і `tr_…`.
  2. Stripe Dashboard (test mode) → Connect → акаунт майстра → Transfers → `tr_…` → **Reverse transfer** на повну суму, коли на балансі з'являться кошти (або домовся з майстром).
  3. Якщо повернути не вдається — збиток платформи; запиши в облік і за потреби заблокуй акаунт майстра.

Усі сценарії й результати — у [docs/PAYMENT_TESTS.md](docs/PAYMENT_TESTS.md).

### E2E оплати (Playwright, локально)

```powershell
cd backend
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m playwright install chromium
$env:ADMIN_EMAILS="admin@demo.es"; .\.venv\Scripts\python -m uvicorn app.main:app --port 8000   # окремий термінал
# stripe listen — як у кроці 3 вище, окремий термінал
$env:E2E="1"; .\.venv\Scripts\python -m pytest tests/e2e -m e2e -v
```
Потрібен `pro1@demo.es` з пройденим тестовим онбордингом Stripe. Звичайний `pytest -q` E2E пропускає. Після тестів зупини uvicorn і `stripe listen`.

Акаунти майстрів створюються через **Accounts v2** (`dashboard: express`, `losses_collector: stripe`, конфігурації merchant + recipient). Нові платформи Stripe не можуть створювати v1-акаунти, де збитки несе платформа (перевірено в test mode 28.11.2026). Онбординг, перевірка готовності й перекази працюють через v1 API з тим самим `acct_…`.

Схема «separate charges and transfers»:
- Checkout з `transfer_group`; гроші лишаються на балансі платформи;
- після підтвердження клієнтом іде Transfer з `source_transaction`; при скасуванні робиться Refund;
- статус платежу змінює **тільки** вебхук із перевіркою підпису, повторні події відсікаються за `event.id`.

## Приватність і безпека сесій

- **Cookies:** банер (`js/consent.js`) з «Aceptar todo / Rechazar todo / Configurar», cookie `obramap_consent` на 12 міс., журнал згод `consent_logs` для авторизованих (3 роки). Нова версія політики: зміни `POLICY_VERSION` у `consent.js` **і** `COOKIE_POLICY_VERSION` у config (тест перевіряє, що вони рівні). Нові cookies спершу додай у `CATEGORIES` і `cookies.html`.
- **Шрифти й Leaflet** — локально (`frontend/fonts`, `frontend/vendor`). До згоди сторонній запит лише до tile.openstreetmap.org.
- **Сесії:** JWT з `jti` і `tv`. «Cerrar sesión» відкликає цей токен (`revoked_tokens`), «Cerrar todas las sesiones», зміна пароля й видалення акаунта збільшують `users.token_version`. Те саме перевіряється для WebSocket, відкриті сокети закриваються з кодом 4401. «Recordarme» = 30 днів, без нього — сесійна cookie (JWT 2 год).
- **CSP** задає застосунок (`main.py`, однаковий для dev, тестів і проду; Caddy передає заголовок як є): `script-src 'self'` без inline-скриптів (сторінки вантажать `js/main.js`), стилі `'self' 'unsafe-inline'` (атрибути style у шаблонах і Leaflet), тайли OSM, `connect-src` = свій wss, `frame-ancestors 'none'`, `form-action` + Stripe Checkout і Google. Порушення летять у `/api/csp-report` (лог `obramap.csp`). `CSP_REPORT_ONLY=true` у `.env` вмикає режим Report-Only для перевірки нових сторінок.
- **Мої дані:** `GET /api/account/export` (JSON, 5/год), `POST /api/account/delete` (пароль або «ELIMINAR»; блокується, поки є гроші в дорозі або спір).

## Підтвердження email

- Після реєстрації email+паролем іде лист з одноразовим посиланням `/verificar.html?token=…` (24 год, у БД тільки SHA-256). Google-акаунти підтверджені одразу.
- Без підтвердження можна дивитись карту й профілі; публікація, чат (REST і WebSocket), пропозиції й оплата → 403. Банер «Confirma tu email» з «Reenviar» (раз на 2 хв, 5 на добу).
- «Mi cuenta» → «Cambiar email»: новий адрес треба підтвердити, до того працює старий.

## Месенджер

- `messages.html`: зліва розмови, справа чат (на телефоні два екрани), лічильник 💬 у topbar на всіх сторінках.
- Розмова = клієнт + майстер + робота (або без роботи для загального питання). Писати можуть тільки учасники, решта отримує 404.
- Реальний час: `GET /api/ws` (тільки push), авторизація через ту саму httpOnly JWT-cookie і перевірку `Origin`. Якщо сокет недоступний, сторінка опитує сервер кожні 4 с. Хаб живе в одному процесі, як і rate limiter.
- Угода в чаті: картка-пропозиція — це звичайний `Quote`; «Aceptar y pagar» запускає той самий Stripe Checkout, сума береться з бази. Майстер позначає «terminada», клієнт підтверджує. Кожна зміна статусу з'являється в чаті як системне повідомлення.
- Фото в чаті зберігаються в `backend/chat_uploads/` (не в публічному `/uploads`) і віддаються тільки учасникам.
- Якщо отримувач офлайн, йому йде лист, не частіше ніж раз на 15 хв на розмову.

## Google-вхід

У Google Cloud Console створи OAuth Client (Web). Як Authorized redirect URI вкажи `http://localhost:8000/api/auth/google/callback`. `GOOGLE_CLIENT_ID` і `GOOGLE_CLIENT_SECRET` впиши в `.env`.

## Пошта

Провайдер обирає `EMAIL_PROVIDER`:
- `smtp` (локально): Gmail — увімкни 2FA, створи App password і заповни `SMTP_USER` / `SMTP_PASSWORD`.
- `brevo` (сервер, бо DigitalOcean блокує SMTP): `BREVO_API_KEY` з Brevo → SMTP & API → API Keys; `SMTP_FROM` має бути підтвердженим відправником у Brevo (зараз — Gmail власника). Безкоштовно 300 листів/день. Поки немає свого домену з SPF/DKIM, листи з адресою @gmail.com через Brevo можуть потрапляти в спам.

Без налаштувань листи тільки пишуться в лог. Таймаут 15 с, 3 спроби (тимчасові помилки), ключ ніколи не логується, відправка завжди у фоні. Шаблони — `services/notifications.py` (HTML + текст, посилання на «Mi cuenta → Avisos»). Листи про нові повідомлення/пропозиції і нагадування можна вимкнути; про оплату і спори йдуть завжди; на видалені акаунти (`*.invalid`) — ніколи.

## Продакшн (сервер)

**Сайт:** https://165.22.27.210.sslip.io (DigitalOcean droplet, Ubuntu 24.04, 2 GB RAM, FRA1; HTTPS від Let's Encrypt через Caddy). Вхід на сервер: `ssh obramap` (тільки ключ, пароль вимкнено). Що лишилось зробити — у [TODO.md](TODO.md).

Стек: `docker-compose.prod.yml` = Caddy (HTTPS, WebSocket) → `api` (gunicorn, 1 uvicorn-воркер) + `worker` (нагадування й листи) + `db` (PostGIS 16, порт назовні закритий). Ліміти пам'яті на всі контейнери, swap 2 GB. Код на сервері: `/opt/obramap` (клон bare-репо `/opt/obramap.git`), секрети: `/opt/obramap/.env` (права 600, не в git).

Безпека: ufw пускає лише 22/80/443, fail2ban на SSH, автооновлення безпеки, `DEBUG=false` (`/api/docs` і `/openapi.json` віддають 404), CORS тільки з адреси сайту.

**Що працює на сервері (перевірено 28.11.2026, оновлено 29.11.2026):** реєстрація і вхід (email+пароль), карта і список, публікація роботи, профілі й пошук майстрів, месенджер у реальному часі (wss) з двох браузерів, пропозиції, Stripe Connect onboarding (test mode), Checkout зі справжніми підписаними вебхуками, повернення коштів. Мобільна версія. 29.11: банер cookies, CSP і заголовки безпеки, відкликання сесій, «Mi cuenta» (експорт, видалення), **листи через Brevo API** (тестовий лист дійшов у «Вхідні» Gmail). Вхід через Google відкриває сторінку Google з правильним redirect_uri; повний вхід ще не перевірено.

**Оновити сайт** (з цього ПК; remote `prod` уже додано):
```powershell
git push prod master
ssh obramap /opt/obramap/deploy/deploy.sh   # git pull → build → alembic upgrade → restart → /api/health
```

**Бекапи:** cron щодня о 03:30 (UTC) запускає `deploy/backup.sh`: pg_dump + архів фото у `/var/backups/obramap`, зберігає 7 останніх. Відновлення перевірено. Відновити базу (сайт на час відновлення зупиняється):
```powershell
ssh obramap "ls -1t /var/backups/obramap"
ssh obramap /opt/obramap/deploy/backup.sh restore /var/backups/obramap/db-YYYYMMDD-HHMM.dump
```

**Моніторинг (UptimeRobot, безкоштовно):**
1. Зареєструйся на https://uptimerobot.com (Free plan).
2. «+ New monitor» → тип **HTTP(s) – Keyword**, URL `https://165.22.27.210.sslip.io/api/health`, keyword `"db":"ok"`, інтервал 5 хв.
3. У «Alert contacts» додай свій email (і за бажанням Telegram) і познач його для цього монітора.
4. Збережи; статус має стати «Up». Лист прийде, якщо сайт або база впадуть.
5. Після переходу на власний домен заміни URL у моніторі.

**Логи:**
```powershell
ssh obramap "cd /opt/obramap && docker compose -f docker-compose.prod.yml logs --tail 200 api"      # або worker, caddy, db
ssh obramap "cd /opt/obramap && docker compose -f docker-compose.prod.yml logs -t --since 1h api | grep -iE 'error|stripe'"
ssh obramap "tail -n 50 /var/log/obramap-backup.log"
```

**Stripe:** у test-акаунті два вебхуки на `https://165.22.27.210.sslip.io/api/stripe/webhook` (platform — 10 подій і connect — `account.updated`; разом код обробляє 11 подій), обидва `whsec_` у серверному `.env`. Локальний dev і сервер працюють з **одним** test-акаунтом Stripe, тому ключі ідемпотентності й `metadata.env` містять мітку середовища (хеш `PUBLIC_URL`), вебхук ігнорує чужі події, а автоматичні повернення робить тільки для сесій зі своєю міткою. Після оновлення коду перезапускай локальний сервер, який слухає `stripe listen`: стара збірка 28.11 повернула гроші за оплату на сервері.

- Веб-воркер один, бо хаб чату, «в мережі» і rate limit живуть у пам'яті процесу. Нагадування не дублюються навіть при кількох процесах (таблиця `chat_reminders`).

## Структура

```
backend/app/core      config, db, security (argon2, JWT, rate limit), deps
backend/app/models    user, job, contractor_profile, quote, payment (+stripe_events), review, geocode_cache
backend/app/api       auth, google, jobs (+geo), contractors, quotes, payments, stripe_webhook, reviews
backend/app/services  geo (Nominatim + кеш), email, notifications, stripe_service
backend/alembic       міграції 0001–0014
backend/seed.py       демо-дані
frontend/             index.html (карта), contractor.html, dashboard.html, css/, js/ (ES-модулі)
```

Що додано понад структуру з CLAUDE.md і навіщо:
- `backend/db-init/` створює тестову базу при першому старті контейнера;
- `backend/uploads/` зберігає фото робіт (у `.gitignore`);
- `backend/chat_uploads/` — приватні фото з чату, не віддаються статикою (у `.gitignore`);
- `frontend/messages.html` + `js/messages.js` (сторінка чату) і `js/inbox.js` (WebSocket, лічильник і кнопки «Escribir…» на всіх сторінках);
- `backend/app/models|schemas|api/conversation(s).py`, `services/chat.py` — месенджер;
- `backend/seed.py` наповнює dev-базу демо-даними;
- `frontend/js/dashboard.js` і `reviews.js` — контролер сторінки `dashboard.html` і відгуки;
- `.claude/launch.json` потрібен для прев'ю в Claude Code;
- `backend/Dockerfile`, `.dockerignore`, `docker-compose.prod.yml`, `deploy/` (deploy.sh, backup.sh) — продакшн-сервер;
- `TODO.md` — що лишилось до запуску, по пріоритету;
- `docs/PAYMENT_TESTS.md` — таблиця сценаріїв оплати (очікувано → факт → статус);
- `backend/tests/e2e/` + `backend/requirements-dev.txt` — E2E оплати в браузері (Playwright), не входять у прод-образ;
- `frontend/aviso-legal.html`, `privacidad.html`, `cookies.html`, `terminos.html` — юридичні сторінки (Іспанія: LSSI-CE, RGPD); посилання у футері з `ui.js`;
- `frontend/404.html`, `500.html`, `favicon.svg` — сторінки помилок і іконка;
- `frontend/assets/icons/` — іконки категорій і розділів (WebP 64 px); відповідність категорія → іконка тільки в `CATEGORIES` у `js/ui.js`;
- `frontend/verificar.html` + `js/verify.js`, `frontend/restablecer.html` + `js/reset.js` — підтвердження email і відновлення пароля; `backend/app/services/verification.py` — одноразові хешовані токени й ліміти (реєстрація, «Reenviar», зміна email, скидання пароля);
- `frontend/admin.html` + `js/admin.js` + `css/admin.css`, `backend/app/api/admin.py`, `schemas/admin.py` — сторінка спорів (окремий домен з власними правами доступу).
