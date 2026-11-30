# ObraMap 2.0

Безкоштовна платформа ремонтних робіт у Барселоні з картою (як InfoJobs, але для ремонтів). Клієнти публікують роботи, майстри знаходять їх на карті, спілкуються в чаті та надсилають орієнтовний кошторис. Жодних оплат і комісій — гроші сторони узгоджують між собою поза сайтом. Інтерфейс іспанською.

## Що потрібно

- Windows / macOS / Linux
- Docker Desktop (для PostgreSQL 16 + PostGIS)
- Python 3.12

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

**Демо-акаунти** (пароль `Demo1234`): `cliente@demo.es` (клієнт), `pro1@demo.es` … `pro4@demo.es` (майстри), `admin@demo.es` (адмін, якщо вказано в `ADMIN_EMAILS`).

## Тести

```powershell
cd backend
.\.venv\Scripts\python -m pytest -q
```

Тести працюють з окремою базою `obramap_test`. Nominatim у тестах замоканий.

### E2E тести (Playwright, локально)

```powershell
cd backend
.\.venv\Scripts\python -m pip install -r requirements-dev.txt
.\.venv\Scripts\python -m playwright install chromium
$env:ADMIN_EMAILS="admin@demo.es"; .\.venv\Scripts\python -m uvicorn app.main:app --port 8000   # окремий термінал
$env:E2E="1"; .\.venv\Scripts\python -m pytest tests/e2e -m e2e -v
```
Звичайний `pytest -q` E2E пропускає. Після тестів зупини uvicorn.

## Угода в чаті (без грошей)

- Майстер надсилає орієнтовний кошторис (`Presupuesto`: ціна і термін — тільки як інформація).
- Клієнт натискає «Aceptar» або «Rechazar».
- Після виконання роботи майстер натискає «Trabajo terminado», клієнт — «Confirmar», після чого відкривається можливість залишити відгук.
- Оплата й домовленості проходять напряму між клієнтом і майстром поза ObraMap.

## Модерація: скарги, попередження і бан (`/admin.html`)

- **Кнопка «Denunciar»** у профілі майстра, в оголошенні та в чаті (причина зі списку: *No pagó / No se presentó / Trabajo mal hecho / Trato abusivo / Spam o estafa / Otro* + коментар, rate limit 5/год на акаунт).
- **Доступ до `/admin.html`:** тільки акаунти з `ADMIN_EMAILS` **з підтвердженим email**. Адмін не може попередити або забанити сам себе.
- **Попередження (`Advertencia`):** обов'язкова причина й коментар. 1-ше і 2-ге → лист і банер на сайті («Advertencia X de 3»). 3-тє попередження → автоматичний перманентний бан. Помилкове попередження можна зняти (`Quitar advertencia`).
- **Прямий бан / розбан (`Banear ahora` / `Desbanear`):** потребують повторного підтвердження (пароль або «CONFIRMAR» для Google-акаунта).
- **Наслідки бану:** усі сесії (HTTP і WebSocket) відкликаються одразу, вхід заблоковано, оголошення і профіль приховані, повторна реєстрація з тим самим email або Google-акаунтом неможлива. Дані не видаляються (зберігаються як докази).
- **Журнал `admin_actions`:** незмінний (тригер БД забороняє UPDATE/DELETE). Перегляд чату адміном (тільки читання) теж записується в журнал.

## Приватність і безпека сесій

- **Cookies:** банер (`js/consent.js`) з «Aceptar todo / Rechazar todo / Configurar», cookie `obramap_consent` на 12 міс., журнал згод `consent_logs` для авторизованих (3 роки). Нова версія політики: зміни `POLICY_VERSION` у `consent.js` **і** `COOKIE_POLICY_VERSION` у config (тест перевіряє, що вони рівні).
- **Шрифти й Leaflet** — локально (`frontend/fonts`, `frontend/vendor`). До згоди сторонній запит лише до tile.openstreetmap.org.
- **Сесії:** JWT з `jti` і `tv`. «Cerrar sesión» відкликає цей токен (`revoked_tokens`), «Cerrar todas las sesiones», зміна пароля, видалення акаунта і бан збільшують `users.token_version`. Те саме перевіряється для WebSocket (код 4401). «Recordarme» = 30 днів, без нього — сесійна cookie (JWT 2 год).
- **CSP** задає застосунок (`main.py`, однаковий для dev, тестів і проду): `script-src 'self'` без inline-скриптів, стилі `'self' 'unsafe-inline'`, тайли OSM, `connect-src` = свій wss, `frame-ancestors 'none'`, `form-action 'self' https://accounts.google.com`. Порушення летять у `/api/csp-report`.
- **Мої дані:** `GET /api/account/export` (JSON, 5/год), `POST /api/account/delete` (пароль або «ELIMINAR»).

## Підтвердження email

- Після реєстрації email+паролем іде лист з одноразовим посиланням `/verificar.html?token=…` (24 год, у БД тільки SHA-256). Google-акаунти підтверджені одразу.
- Без підтвердження можна дивитись карту й профілі; публікація, чат (REST і WebSocket), пропозиції й скарги → 403. Банер «Confirma tu email» з «Reenviar» (раз на 2 хв, 5 на добу).
- «Mi cuenta» → «Cambiar email»: нову адресу треба підтвердити, до того працює стара.

## Месенджер

- `messages.html`: зліва розмови, справа чат (на телефоні два екрани), лічильник 💬 у topbar на всіх сторінках.
- Розмова = клієнт + майстер + робота (або без роботи для загального питання). Писати можуть тільки учасники, решта отримує 404.
- Реальний час: `GET /api/ws` (тільки push), авторизація через ту саму httpOnly JWT-cookie і перевірку `Origin`. Якщо сокет недоступний, сторінка опитує сервер кожні 4 с.
- Фото в чаті зберігаються в `backend/chat_uploads/` (не в публічному `/uploads`) і віддаються тільки учасникам.
- Якщо отримувач офлайн, йому йде лист, не частіше ніж раз на 15 хв на розмову.

## Google-вхід

У Google Cloud Console створи OAuth Client (Web). Як Authorized redirect URI вкажи `http://localhost:8000/api/auth/google/callback`. `GOOGLE_CLIENT_ID` і `GOOGLE_CLIENT_SECRET` впиши в `.env`.

## Пошта

Провайдер обирає `EMAIL_PROVIDER`:
- `smtp` (локально): Gmail — увімкни 2FA, створи App password і заповни `SMTP_USER` / `SMTP_PASSWORD`.
- `brevo` (сервер, бо DigitalOcean блокує SMTP): `BREVO_API_KEY` з Brevo → SMTP & API → API Keys; `SMTP_FROM` має бути підтвердженим відправником у Brevo (`noreply@obramap.eu`). Безкоштовно 300 листів/день.

Без налаштувань листи тільки пишуться в лог. Таймаут 15 с, 3 спроби (тимчасові помилки), ключ ніколи не логується, відправка завжди у фоні. Шаблони — `services/notifications.py`.

## Продакшн (сервер)

**Сайт:** https://obramap.eu (редирект 301 з `www.obramap.eu` і `165.22.27.210.sslip.io` через `deploy/Caddyfile`; DigitalOcean droplet, Ubuntu 24.04, 2 GB RAM, FRA1; HTTPS від Let's Encrypt через Caddy). Вхід на сервер: `ssh obramap` (тільки ключ, пароль вимкнено). Що лишилось зробити — у [TODO.md](TODO.md).

Стек: `docker-compose.prod.yml` = Caddy (HTTPS, WebSocket) → `api` (gunicorn, 1 uvicorn-воркер) + `worker` (нагадування й листи) + `db` (PostGIS 16, порт назовні закритий). Ліміти пам'яті на всі контейнери, swap 2 GB. Код на сервері: `/opt/obramap`, секрети: `/opt/obramap/.env` (права 600, не в git).

**Оновити сайт** (з цього ПК; remote `prod` уже додано):
```powershell
git push prod master
ssh obramap /opt/obramap/deploy/deploy.sh   # git pull → build → alembic upgrade → restart → /api/health
```

**Бекапи:** cron щодня о 03:30 (UTC) запускає `deploy/backup.sh`: pg_dump + архів фото у `/var/backups/obramap`, зберігає 7 останніх. Відновити базу:
```powershell
ssh obramap "ls -1t /var/backups/obramap"
ssh obramap /opt/obramap/deploy/backup.sh restore /var/backups/obramap/db-YYYYMMDD-HHMM.dump
```

**Логи:**
```powershell
ssh obramap "cd /opt/obramap && docker compose -f docker-compose.prod.yml logs --tail 200 api"      # або worker, caddy, db
ssh obramap "tail -n 50 /var/log/obramap-backup.log"
```

## Структура

```
backend/app/core      config, db, security (argon2, JWT, rate limit), deps
backend/app/models    user, job, contractor_profile, quote, moderation, review, conversation, geocode_cache
backend/app/api       auth, account, google, jobs (+geo), contractors, quotes, reviews, conversations, chat_tools, reports, admin
backend/app/services  geo (Nominatim + кеш), email, notifications, chat, verification
backend/alembic       міграції 0001–0015
backend/seed.py       демо-дані
frontend/             index.html (карта), contractor.html, dashboard.html, messages.html, admin.html, css/, js/ (ES-модулі)
```
