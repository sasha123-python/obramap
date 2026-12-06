# ObraMap 2.0 — правила проєкту

Відповідай українською. Інтерфейс сайту іспанською (пізніше додамо каталанську).

## Ідея
Безкоштовна платформа ремонтних і будівельних робіт у Барселоні з картою (як InfoJobs, але для ремонтів).
- **Клієнт** публікує роботу (назва, опис, бюджет, адреса, категорія), і вона з'являється маркером на карті.
- **Майстер** має профіль (категорії, зона роботи, фото робіт, рейтинг), бачить роботи поруч і надсилає орієнтовний кошторис (`Presupuesto`).
- Клієнт шукає майстра на карті або в списку за категорією, радіусом і рейтингом, спілкується в чаті, приймає чи відхиляє пропозицію.
- **Без оплат і комісій:** сайт — безкоштовний посередник для знайомства; ціну й оплату сторони вирішують між собою поза сайтом.
- Після «Trabajo terminado» → «Confirmar» клієнт залишає відгук.
- **Модерація:** скарги з профілю, чату й оголошень → адмін-черга `/admin.html`, попередження (1 і 2 — лист + банер; 3-тє — автобан), прямий бан/розбан з підтвердженням, незмінний журнал дій.

## Що зробив Gemini (30.11 – 03.12.2026, злито в `master` і задеплоєно, коміт 1d081f1)
- **Безкоштовна модель** (`feat/free-platform`, міграція 0015): Stripe, оплати, комісію, мінімум 20 € і платіжні таблиці видалено повністю. Старі записи про Stripe у `docs/PROGRESS.md` — історія, не поточний стан.
- **Модерація**: скарги → «Denuncias y sanciones», 1–2 попередження (лист + банер), 3-тє → автобан, бан/розбан з підтвердженням, відкликання HTTP+WS сесій, приховування оголошень/профілю, блок повторної реєстрації, незмінний журнал.
- **Фото робіт**: WebP full/thumb, без EXIF, галерея, lightbox, адмін може видалити.
- **4 мови** ES (основна) / EN / RU / CA: `frontend/i18n/*.json` + `js/i18n.js` (`t()`, `tRaw()`, `tErr()` перекладає іспанські помилки бекенду, `getLocale()`), перемикач, `user.lang` (міграція 0017), листи мовою користувача (`services/notifications.py`), банер «prevalece la versión en español» на юридичних сторінках. Переклад **неповний** (~175 ключів, багато тексту ще захардкоджено іспанською). Слова для перевірки носієм — `docs/TRANSLATIONS_REVIEW.md`.
- **Статус майстра** «disponible esta semana» (скидається через 7 днів, крапка на карті/списку/профілі, фільтр; міграція 0018).
- **Обране** (зірочки, «Mis favoritos», захист від IDOR, фільтр забанених/видалених; міграція 0019).
- **Статистика адміна**: таблиця `daily_stats` (міграція 0020), агрегація у worker, вкладка з SVG-графіками.
- **Тур** `js/tour.js`: онбординг-спотлайт для клієнта, майстра й адміна, 4 мови, клавіатура, мобільна версія.
- Гілки: основна — `master` (гілки `main` немає), remote `prod`. Старі гілки `feat/*`, `fix/security-ux` вже злиті.

## Стек (не міняти без мого дозволу)
- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2 (async) + asyncpg, GeoAlchemy2, Alembic, Pydantic v2 + pydantic-settings.
- **БД:** PostgreSQL 16 + PostGIS (у Docker). Гео-пошук через `ST_DWithin`.
- **Auth:** email+пароль (argon2) і Google OAuth (Authlib). JWT (тільки PyJWT) в httpOnly cookie.
- **Пошта:** Brevo API (прод) / SMTP Gmail (локально) через фонові задачі.
- **Геокодинг:** Nominatim з кешем у БД і debounce на фронті.
- **Frontend:** чистий HTML + CSS + JS (ES-модулі), без фреймворків і без збирача. Карта на Leaflet 1.9.
- **Тести:** pytest + httpx, E2E — Playwright (Chromium). Форматування і лінт — ruff (тільки dev, `backend/ruff.toml`, рядок 120): `ruff format .` і `ruff check .` з `backend/`.

## Структура
```
ObraMap2.0/
├── CLAUDE.md
├── GEMINI.md
├── README.md
├── TODO.md
├── docker-compose.yml        # postgres+postgis
├── .env.example
├── backend/
│   ├── requirements.txt
│   ├── alembic.ini
│   ├── alembic/
│   ├── app/
│   │   ├── main.py           # створення app, CORS, CSP, обробники помилок, роутери, статика, lifespan
│   │   ├── core/             # config.py, db.py, security.py, deps.py
│   │   ├── models/           # user, contractor_profile, job, quote, moderation, review, conversation, geocode_cache, favorite, stats
│   │   ├── schemas/          # pydantic-схеми для кожної моделі
│   │   ├── api/              # auth, account, google, jobs, contractors, quotes, reviews, conversations, chat_tools, reports, admin, favorites, seo (robots, sitemap, мета-теги спільних посилань)
│   │   └── services/         # geo, email, notifications, chat, verification, stats
│   └── tests/                # pytest; tests/e2e — Playwright
├── deploy/                   # Caddyfile, deploy.sh, backup.sh
├── docs/                     # PROGRESS.md, TRANSLATIONS_REVIEW.md, screenshots/
└── frontend/
    ├── index.html            # карта + список (головна)
    ├── contractor.html       # публічний профіль майстра
    ├── dashboard.html        # мої роботи / мої пропозиції / обране / Mi cuenta
    ├── messages.html         # месенджер
    ├── admin.html            # Denuncias y sanciones + статистика (тільки ADMIN_EMAILS)
    ├── 404.html, 500.html, verificar.html, restablecer.html, aviso-legal/privacidad/cookies/terminos.html
    ├── i18n/                 # es.json (основна), en.json, ru.json, ca.json
    ├── css/                  # tokens.css, base.css, components.css, admin.css
    └── js/                   # api.js, auth.js, map.js, jobs.js, contractors.js, quotes.js, reviews.js, messages.js, inbox.js, admin.js, ui.js, i18n.js, tour.js, favorites.js, account.js, consent.js, dashboard.js, main.js
```
Нові папки або файли створюй тільки якщо без них не обійтись, і поясни чому.

## Дизайн (тримати таким самим, як у старій версії)
Еталон: `D:\ObraMap-old-archive\v2-google-oauth\frontend\index.html` (стара версія, поза репозиторієм).
- Темна тема: `--bg #0f0f0f`, `--surface #1a1a1a`, `--surface2 #242424`, `--border #2e2e2e`, `--text #f0ede8`, `--dim #888`, `--dimmer #555`.
- Акцент: помаранчевий `--accent #f5a623`, `--red #e8380e`, `--green #22c55e`, радіус `10px`.
- Шрифти: **Syne** для заголовків і логотипа, **Inter** для тексту (self-hosted у `frontend/fonts`). Логотип: `Obra<span>Map</span>`, де "Map" акцентним кольором.
- Макет: topbar 56px (логотип, фільтри-пігулки з емодзі, кнопки), зліва сайдбар зі списком, справа карта на весь екран, панель деталей знизу справа, модалки, toast.
- Категорії: renovation 🏗 Reformas, electrical ⚡ Electricidad, plumbing 🔧 Fontanería, painting 🎨 Pintura, carpentry 🪵 Carpintería, tiling 🪟 Suelos, roofing 🏠 Cubiertas, demolition ⛏ Demolición.
- Мобільна версія: сайдбар стає нижньою шторкою, а не зникає.

## Помилки старої версії, які не можна повторити
- Дублікати коду: одна функція — одне місце (`api.js` єдиний HTTP-клієнт, `ui.js` для toast/модалок).
- Затримка 350 мс на кліку: жодних мережевих запитів на кожне натискання. Debounce 300 мс на пошуку адрес, кеш геокодингу, маркери через `L.layerGroup`/кластеризацію, без перемальовування всієї карти.
- JWT: `sub` завжди рядок. Один JWT-пакет.
- `.env` шукати відносно кореня проєкту, а не CWD.
- CORS додавати до роутерів, origins брати з `.env`, без `*`.
- OAuth `postMessage` тільки з конкретним origin.
- Без захардкоджених шляхів і URL: `API_BASE` визначається з `location`.
- Контакти клієнта видно тільки авторизованому майстру. Rate limit на логін, контакт і скарги, блокування після 5 невдалих входів.

## Сервер (продакшн)
- Сайт: https://obramap.eu (редирект 301 з `www.obramap.eu` і `165.22.27.210.sslip.io` через `deploy/Caddyfile`), DigitalOcean droplet (Ubuntu 24.04, 2 GB, FRA1).
- Вхід: `ssh obramap` (тільки ключ). Код у `/opt/obramap`, секрети в `/opt/obramap/.env` (600). Ключі й паролі в чат і логи не виводити.
- Працює: реєстрація з підтвердженням email і відновлення пароля (Brevo API від `noreply@obramap.eu` з DKIM/DMARC), карта, роботи, майстри, месенджер (wss), пропозиції, Google OAuth (`obramap.eu`), «Mi cuenta» (зміна email, експорт, видалення), адмінка «Denuncias y sanciones» `/admin.html` (тільки `ADMIN_EMAILS` з підтвердженим email). Не працює: SMTP (DO блокує, тому Brevo). Решта — `TODO.md`.
- Деплой: `git push prod master`, потім `ssh obramap /opt/obramap/deploy/deploy.sh` (git pull → build → alembic → restart → /api/health). Зміни на сервері — тільки після мого «так».
- Відновити базу: `ssh obramap /opt/obramap/deploy/backup.sh restore /var/backups/obramap/db-….dump` (щоденний бекап о 03:30 UTC, 7 останніх).
- Логи: `ssh obramap "cd /opt/obramap && docker compose -f docker-compose.prod.yml logs --tail 200 api"` (також worker, caddy, db).

## Як працювати
- Перед зміною читай існуючий код і не роби зайвих рефакторів.
- Коли міняєш файл, показуй мені його повністю, а не патч.
- Шукай баги сам до того, як здати роботу. Після кожного етапу запускай тести і перевіряй сторінку в браузері.
- Звіт після етапу: до 8 рядків (що зроблено, які баги знайдено, як перевірити).
