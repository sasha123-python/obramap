# ObraMap 2.0 — правила проєкту

Відповідай українською. Інтерфейс сайту іспанською (пізніше додамо каталанську).

## Ідея
Маркетплейс ремонтних і будівельних робіт у Барселоні з картою.
- **Клієнт** публікує роботу (назва, опис, бюджет, адреса, категорія), і вона з'являється маркером на карті.
- **Майстер** має профіль (категорії, зона роботи, фото робіт, рейтинг), бачить роботи поруч і надсилає пропозицію з ціною.
- Клієнт шукає майстра на карті або в списку за категорією, радіусом і рейтингом, порівнює пропозиції й приймає одну.
- **Оплата з комісією:** клієнт платить через Stripe, гроші тримаються до завершення роботи, після підтвердження клієнтом переходять майстру, а платформа бере комісію (`PLATFORM_FEE_PERCENT`, за замовчуванням 10).
- Після завершення клієнт залишає відгук.

## Стек (не міняти без мого дозволу)
- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2 (async) + asyncpg, GeoAlchemy2, Alembic, Pydantic v2 + pydantic-settings.
- **БД:** PostgreSQL 16 + PostGIS (у Docker). Гео-пошук через `ST_DWithin`.
- **Auth:** email+пароль (argon2) і Google OAuth (Authlib). JWT (тільки PyJWT) в httpOnly cookie.
- **Оплата:** Stripe Connect (Express accounts, "separate charges and transfers"). Тільки test mode. Перед кодом перевір актуальну документацію Stripe.
- **Пошта:** SMTP (Gmail) через фонові задачі.
- **Геокодинг:** Nominatim з кешем у БД і debounce на фронті.
- **Frontend:** чистий HTML + CSS + JS (ES-модулі), без фреймворків і без збирача. Карта на Leaflet 1.9.
- **Тести:** pytest + httpx.

## Структура
```
ObraMap2.0/
├── CLAUDE.md
├── README.md
├── docker-compose.yml        # postgres+postgis
├── .env.example
├── backend/
│   ├── requirements.txt
│   ├── alembic.ini
│   ├── alembic/
│   ├── app/
│   │   ├── main.py           # створення app, CORS, роутери, lifespan
│   │   ├── core/             # config.py, db.py, security.py, deps.py
│   │   ├── models/           # user, contractor_profile, job, quote, payment, review, geocode_cache
│   │   ├── schemas/          # pydantic-схеми для кожної моделі
│   │   ├── api/              # auth, google, jobs, contractors, quotes, payments, stripe_webhook, reviews
│   │   └── services/         # geo, email, stripe_service, notifications
│   └── tests/
├── frontend/
│   ├── index.html            # карта + список (головна)
│   ├── contractor.html       # публічний профіль майстра
│   ├── dashboard.html        # мої роботи / мої пропозиції / оплати
│   ├── css/                  # tokens.css, base.css, components.css
│   └── js/                   # api.js, auth.js, map.js, jobs.js, contractors.js, quotes.js, payments.js, ui.js
└── _old/                     # СТАРА версія, тільки як довідка, не імпортувати
```
Нові папки або файли створюй тільки якщо без них не обійтись, і поясни чому.

## Дизайн (тримати таким самим, як у старій версії)
Еталон: `_old/v2-google-oauth/frontend/index.html`.
- Темна тема: `--bg #0f0f0f`, `--surface #1a1a1a`, `--surface2 #242424`, `--border #2e2e2e`, `--text #f0ede8`, `--dim #888`, `--dimmer #555`.
- Акцент: помаранчевий `--accent #f5a623`, `--red #e8380e`, `--green #22c55e`, радіус `10px`.
- Шрифти: **Syne** для заголовків і логотипа, **Inter** для тексту. Логотип: `Obra<span>Map</span>`, де "Map" акцентним кольором.
- Макет: topbar 56px (логотип, фільтри-пігулки з емодзі, кнопки), зліва сайдбар зі списком, справа карта на весь екран, панель деталей знизу справа, модалки, toast.
- Категорії: renovation 🏗 Reformas, electrical ⚡ Electricidad, plumbing 🔧 Fontanería, painting 🎨 Pintura, carpentry 🪵 Carpintería, tiling 🪟 Suelos, roofing 🏠 Cubiertas, demolition ⛏ Demolición.
- Мобільна версія: сайдбар стає нижньою шторкою, а не зникає.
- Винеси токени в `css/tokens.css`, а стилі з HTML у css-файли.

## Помилки старої версії, які не можна повторити
- Дублікати коду: одна функція — одне місце (`api.js` єдиний HTTP-клієнт, `ui.js` для toast/модалок).
- Затримка 350 мс на кліку: жодних мережевих запитів на кожне натискання. Debounce 300 мс на пошуку адрес, кеш геокодингу, маркери через `L.layerGroup`/кластеризацію, без перемальовування всієї карти.
- JWT: `sub` завжди рядок. Один JWT-пакет.
- `.env` шукати відносно кореня проєкту, а не CWD.
- CORS додавати до роутерів, origins брати з `.env`, без `*`.
- OAuth `postMessage` тільки з конкретним origin.
- Без захардкоджених шляхів і URL: `API_BASE` визначається з `location`.
- Контакти клієнта видно тільки авторизованому майстру. Rate limit на логін і контакт, блокування після 5 невдалих входів.
- Гроші: тільки в цілих центах (`int`), статуси платежу міняє тільки вебхук Stripe із перевіркою підпису, ідемпотентність за `event.id`.

## Сервер (продакшн)
- Сайт: https://obramap.eu (редирект 301 з `www.obramap.eu` і `165.22.27.210.sslip.io` через `deploy/Caddyfile`), DigitalOcean droplet (Ubuntu 24.04, 2 GB, FRA1). AWS / Lightsail / Oracle не використовуємо.
- Вхід: `ssh obramap` (тільки ключ). Код у `/opt/obramap`, секрети в `/opt/obramap/.env` (600). Ключі й паролі в чат і логи не виводити, максимум перші 8 символів.
- Працює: реєстрація з підтвердженням email і відновлення пароля (Brevo API від `noreply@obramap.eu` з DKIM/DMARC), карта, роботи, майстри, месенджер (wss), пропозиції, Google OAuth (домен `obramap.eu` додано), Stripe Connect + Checkout + вебхуки + повернення (test mode), «Mi cuenta» (зміна email, експорт, видалення), адмін-сторінка спорів `/admin.html` (тільки `ADMIN_EMAILS` з підтвердженим email). Не працює: SMTP (DO блокує, тому Brevo). Решта — `TODO.md`.
- Деплой: `git push prod master`, потім `ssh obramap /opt/obramap/deploy/deploy.sh` (git pull → build → alembic → restart → /api/health). Зміни на сервері — тільки після мого «так».
- Відновити базу: `ssh obramap /opt/obramap/deploy/backup.sh restore /var/backups/obramap/db-….dump` (щоденний бекап о 03:30 UTC, 7 останніх).
- Логи: `ssh obramap "cd /opt/obramap && docker compose -f docker-compose.prod.yml logs --tail 200 api"` (також worker, caddy, db).
- Dev і прод ділять один test-акаунт Stripe: усі ключі ідемпотентності й `metadata` мають `env_tag()`, автоматичні повернення — тільки для своїх сесій. Не прибирати.

## Як працювати
- Перед зміною читай існуючий код і не роби зайвих рефакторів.
- Коли міняєш файл, показуй мені його повністю, а не патч.
- Шукай баги сам до того, як здати роботу. Після кожного етапу запускай тести і перевіряй сторінку в браузері.
- Звіт після етапу: до 8 рядків (що зроблено, які баги знайдено, як перевірити).
