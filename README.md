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
   $ev = "checkout.session.completed,checkout.session.async_payment_succeeded,checkout.session.async_payment_failed,checkout.session.expired,transfer.created,charge.refunded,refund.failed,account.updated"
   stripe listen --api-key $k --events $ev --forward-to localhost:8000/api/stripe/webhook --forward-connect-to localhost:8000/api/stripe/webhook
   ```
   Скопіюй `whsec_…` з виводу в `STRIPE_WEBHOOK_SECRET` і перезапусти сервер. Секрет не змінюється між запусками для того самого ключа.
4. Пройди сценарій:
   - майстер у «Mi panel» натискає «Activar cobros» і проходить тестовий онбординг;
   - клієнт приймає пропозицію і натискає «Pagar»;
   - вводить картку `4242 4242 4242 4242`, будь-яку майбутню дату і будь-який CVC;
   - після вебхука платіж стає «reservado»;
   - «Confirmar obra terminada» запускає переказ майстру (сума − `PLATFORM_FEE_PERCENT`%);
   - «Cancelar y reembolsar» до переказу повертає гроші клієнту.

Акаунти майстрів створюються через **Accounts v2** (`dashboard: express`, `losses_collector: stripe`, конфігурації merchant + recipient). Нові платформи Stripe не можуть створювати v1-акаунти, де збитки несе платформа (перевірено в test mode 28.11.2026). Онбординг, перевірка готовності й перекази працюють через v1 API з тим самим `acct_…`.

Схема «separate charges and transfers»:
- Checkout з `transfer_group`; гроші лишаються на балансі платформи;
- після підтвердження клієнтом іде Transfer з `source_transaction`; при скасуванні робиться Refund;
- статус платежу змінює **тільки** вебхук із перевіркою підпису, повторні події відсікаються за `event.id`.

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

Gmail: увімкни 2FA, створи App password і заповни `SMTP_USER` / `SMTP_PASSWORD`. Без цих полів листи тільки пишуться в лог сервера.

## Продакшн (сервер)

Стек: `docker-compose.prod.yml` = Caddy (HTTPS, WebSocket) → `api` (gunicorn, 1 uvicorn-воркер) + `worker` (нагадування й листи) + `db` (PostGIS, порт назовні закритий). Секрети лежать у `/opt/obramap/.env` (права 600).
- Оновити сайт: `git push prod master`, потім `ssh obramap /opt/obramap/deploy/deploy.sh` (git pull → build → alembic → restart → /api/health).
- Бекап: cron щодня запускає `deploy/backup.sh` (pg_dump + фото, зберігає 7 останніх у `/var/backups/obramap`). Відновити: `deploy/backup.sh restore <файл.dump>`.
- Веб-воркер один, бо хаб чату, «в мережі» і rate limit живуть у пам'яті процесу. Нагадування не дублюються навіть при кількох процесах (таблиця `chat_reminders`).

## Структура

```
backend/app/core      config, db, security (argon2, JWT, rate limit), deps
backend/app/models    user, job, contractor_profile, quote, payment (+stripe_events), review, geocode_cache
backend/app/api       auth, google, jobs (+geo), contractors, quotes, payments, stripe_webhook, reviews
backend/app/services  geo (Nominatim + кеш), email, notifications, stripe_service
backend/alembic       міграції 0001–0008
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
- `backend/Dockerfile`, `.dockerignore`, `docker-compose.prod.yml`, `deploy/` (deploy.sh, backup.sh) — продакшн-сервер.
