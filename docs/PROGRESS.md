# Чистка коду (`refactor/clean-code`, 06.12.2026)

- **Історія git:** `_old/` видалено з усієї історії (`git filter-repo`), копія — `D:\ObraMap-old-archive\`. SQLite-бази `_old/barberbot-backup/*.db` у git ніколи не потрапляли (`.git/info/exclude`). Force push у prod (сервер: `reset --hard` + `git gc --prune=now`).
- **ruff** (тільки dev, `backend/ruff.toml`, рядок 120): `ruff format` по backend — AST усіх файлів ідентичний; `ruff check` чистий.
- **Backend:** мертвий код (імпорти, `User.is_banned`, `require_client`); 6 однакових валідаторів у `schemas/admin.py` → `ReasonComment`; `anonymize_account`, `start_conversation`, `google_callback` розбито на прості функції; SEO (robots, sitemap, мета-теги `/?job=`, `/contractor.html?id=`) винесено з `main.py` у `api/seo.py` (відповіді побайтово ті самі).
- **Frontend:** `wire()` у `messages.js` → 10 невеликих функцій; прибрано `onLangChange`; ~55 мертвих CSS-правил (стара адмінка спорів/Stripe); 11 невикористаних ключів i18n у 4 мовах.
- **Тести:** лише невикористані імпорти/змінні. До і після: pytest 215 passed + 14 skipped, E2E 14 passed. Кожну тему перевіряв окремий субагент.

---

# Приватність бану й строк модерації (`feat/ban-privacy`, 05.12.2026) — ✅ ГОТОВО

- Бан: `users.banned_email_hash` = HMAC-SHA256(trim+lowercase email, `BAN_HASH_SECRET` з .env, ≥32 символи поза DEBUG). Решта анонімізується, як при видаленні (`account.anonymize_account(banned=True)`), оголошення приховані, але залишаються в БД. Реєстрація, Google і зміна email на цю адресу блокуються. Адмін знаходить забаненого за точним email.
- Розбан тільки знімає хеш. Акаунт не відновлюється, людина може зареєструватись наново.
- Worker раз на добу виконує `purge_old_moderation()`: видаляє попередження й скарги старші за 2 роки та перераховує `warnings_count`. Бан і журнал `admin_actions` лишаються (FK `report_id` знято).
- Міграція 0021: колонка + індекс, знято FK, анонімізовано вже забанених. Privacidad оновлено у 4 мовах.

---

# UX + юридичні сторінки (`feat/ux-legal`, 05.12.2026) — ✅ ГОТОВО (злито й задеплоєно, 3cf7def)

- **UX (коміт 1):** OG/Twitter-теги на всіх сторінках + `og-image.png` 1200×630; HTML віддає `main.py` (`Frontend` → `_page_text`: `%ORIGIN%`, `%OWNER_NAME%`, `%CONTACT_EMAIL%`, власний ETag/304); `/?job=<id>` — мета-теги конкретного оголошення (назва, район, перше фото, екрановано) і відкриття його картки. «Compartir» (`shareLink` в `ui.js`), «Publicado hace 2 horas» (`timeAgo(iso, "long")`), бейдж «Nuevo» < 24 год, лічильники символів (`textarea[data-limit]`, ліміти з `/api/config` → `TEXT_LIMITS` із pydantic-схем), підтвердження закриття заповненої форми (`data-dirty-guard` + beforeunload), кнопка «↑» (`#list`, `main.page`). 404 вже був у стилі з «Ir al mapa».
- **Юридичне (коміт 2):** нові Aviso legal / Privacidad (RGPD ст. 13, строки звірені з кодом) / Cookies (3 cookies + 2 ключі localStorage) / Términos de uso, es + en/ru/ca з банером «prevalece el español». Власник — `OWNER_NAME`, контакт — `CONTACT_EMAIL` у `core/config.py` (одне місце). Галочка «Tengo 18 años o más y acepto…» (той самий `accept_terms`, бекенд 422 `terms_required`; Google — новий акаунт лише з галочкою), `TERMS_VERSION` 2026-12-05. Футер з 4 посиланнями вже був на всіх сторінках.
- Тести: `tests/test_pages.py` (11). pytest 205 passed, E2E 12 passed.

---

# Повна i18n ES/EN/RU/CA (`fix/i18n-full`, 04.12.2026) — ✅ ГОТОВО (злито, не задеплоєно)

> Поточний стан: платформа безкоштовна (міграція 0015). Записи про Stripe нижче — історія.

**Зроблено (фінальний коміт):**
- Увесь текст HTML/JS — через ключі: `messages.js` (системні повідомлення з `m.sys`, `info_summary`, крок угоди, підказки чату з `chat.suggest.*`), `admin.js`, `consent.js`, `inbox.js`; сторінки contractor, dashboard, messages, admin, 404, 500, verificar, restablecer.
- Юридичні сторінки: повний переклад EN/RU/CA у блоках `data-legal`, банер «перевага — іспанська версія» (з іспанською фразою).
- Словники es/en/ru/ca — однакові ключі (~850 рядків), ru з формами one/few/many; чекер чистий.
- Баг: зміна мови на юридичних/помилкових сторінках не зберігалась у профіль (`setLang` тепер бере сесію через `/auth/session`).
- Тести: pytest 194/194, E2E 12/12; браузерний аудит 13 сторінок × 4 мови × 1366/375 (сирих ключів, переповнення, помилок консолі — 0).
- Свідомо іспанською: тіло Google-попапа, старі повідомлення чату без `meta`, системні повідомлення у перегляді адміна.

**Зроблено (проміжний коміт 747660d):**
- `backend/app/core/messages.py` (новий) — єдиний каталог: код помилки → іспанський текст (`ERRORS`), системні повідомлення чату (`SYSTEM`), успішні відповіді (`MESSAGES`), `error_code()`/`ok()`.
- `main.py`: кожна помилка API віддає `{detail, code, params}`; валідація — `code` або `type`+`ctx`; 500 → `server_error`.
- Системні повідомлення чату зберігають `meta={"sys": code, "p": params}`, `MessageOut.sys` → фронт перекладає (старі повідомлення лишаються іспанською). Нагадування, попередження, бан — листи мовою користувача, ціна через `eur()` за локаллю.
- Google-попап передає `code` (саме тіло сторінки попапа поки іспанською).
- `i18n.js`: `tp()` (CLDR-множина, ru one/few/many), `fmtNum`, `timeAgo` (Intl), `tErr(code)`, `tOk`, `data-i18n-alt/-content`.
- Переведено на ключі: `index.html`, `api.js`, `ui.js`, `jobs.js`, `contractors.js`, `quotes.js`, `reviews.js`, `verify.js`, `reset.js`, `auth.js`, `account.js`, `dashboard.js`, `inbox.js`.
- `tests/test_i18n.py`: перевіряє ВСІ вкладені ключі в 4 мовах (відсутні/зайві/порожні, форми множини, плейсхолдери), використані в коді ключі, коди бекенду; CLI `python -m tests.test_i18n`.

**Лишилось:** перевірка перекладів носієм (`docs/TRANSLATIONS_REVIEW.md`), юридичні переклади — юристу; злиття і деплой — після «так» власника.

---

# Безпека і UX (`fix/security-ux`, 30.11.2026)

- **Rate limit за Caddy**: `TRUSTED_PROXIES` (`172.16.0.0/12` у `docker-compose.prod.yml`), `client_ip()` у `core/security.py` читає `X-Forwarded-For` справа лише від довіреного проксі (у `Dockerfile` прибрано `--forwarded-allow-ips "*"`). Тести: `tests/test_client_ip.py` (6).
- **Нейтральні відповіді**: логін більше не віддає 423 (однаковий 401 і таймінг для невідомого/заблокованого акаунта), реєстрація — нейтральний текст 409, «Reenviar» — однаковий 202 без `sent_to`.
- **Непідтверджений «чужий» акаунт**: старше 24 год перезаписується при реєстрації або Google-вході (стара сесія і токени стають невалідними); молодше 24 год або підтверджений — лист власнику «Alguien intentó registrarse con tu email».
- **Модалка спору**: `askText()` у `js/ui.js` замість `prompt()` у `js/payments.js` (CSP-сумісна), оновлено E2E (`test_payments_e2e.py`, `e2e/conftest.py`).
- **Відновлення пароля** («¿Olvidaste tu contraseña?»): `POST /api/auth/password-reset/request` (нейтральний 202, rate limit 5/хв, токен SHA-256 на 1 год через `EmailToken`, лист через Brevo/SMTP) і `POST /api/auth/password-reset/confirm` (відкликає всі сесії через `token_version` і WS, підтверджує email, знімає блокування), сторінка `restablecer.html` + `js/reset.js` + форма в модалці входу. Тести: `tests/test_password_reset.py` (5).
- **Документація**: створено `GEMINI.md`, `PROMPT.md` → `docs/old/PROMPT.md`, звірено 11 подій вебхука (10 platform + `account.updated` Connect).
- Тести: **252 passed** (pytest) + **22 E2E** (Playwright, усі зелені локально з `stripe listen`: оплата, модалка спору, адмінка 375 px, приватність/CSP, вхід і відновлення пароля).

---

# UI-правки + власні іконки (29.11.2026, ніч)

- **Категорії в топбарі** (`ui.js initFilterScroll`): горизонтальний скрол без скролбару, fade і ‹ › тільки з того боку, де ще є категорії (на тачскрінах стрілок немає — свайп), колесо миші крутить убік, ← → Home End між пігулками, вибрана категорія доїжджає у видиму зону (`revealPill`).
- **Банер cookies**: десктоп — праворуч знизу над картою; телефон — на всю ширину з відступом, кнопки в один ряд. `consent.js` виставляє `--cookie-h`: картка деталей, «шторка» на телефоні й футери сторінок піднімаються над банером.
- **Зум Leaflet** → topright (на телефоні під стрічкою категорій): не перетинається ні з карткою, ні з банером.
- **Лічильники**: `plural()` / `count()` в `ui.js` — «1 trabajo / 0 trabajos», «1 profesional», «1 obra completada», «1 año», «1 día» (панель, пропозиції, чат, шаблони). Цифри лічильників і цін — Inter з `tabular-nums` (у Syne «1» дуже широка).
- **Іконки**: 16 PNG 256 px → `frontend/assets/icons/*.webp` 64 px (1,5–2,9 КБ; `sin-disputas@2x` для retina), оригінали й `_incoming_icons` видалені. Одне місце — `CATEGORIES` в `ui.js` (`icon`), хелпери `icon()` / `iconNode()` / `catLabel()`. Замінено: фільтри, теги в списку й панелі, маркери карти (28 px на темній «краплі» з кольоровою рамкою категорії), картка деталей, профіль майстра і форма категорій, вкладки Obras/Profesionales, «Cerca de mí», топбар (Mi panel, Mensajes, Admin, Mi perfil), месенджер (порожній стан, категорія роботи в списку й шапці), адмінка (порожній стан, хронологія), 404. У `<option>` — тільки текст.
- **Знайдено**: `.webp` віддавався як `application/octet-stream` → `mimetypes.add_type` у `main.py` (єдина правка бекенду, лише тип статики); на 375 px у адміна 5 кнопок топбару не влазили → компактніший топбар ≤420 px.
- Тести: `tests/test_static_icons.py` (3). pytest 238 passed.

---

# Прогрес сесії 29.11.2026 (ніч) — підтвердження email + адмін-сторінка спорів

Гілки `feature/email-verification` не було → усе з нуля в master. Міграція 0014 (одна на обидва блоки).

## Блок 1 — Підтвердження email ✅
- Реєстрація email+пароль → один лист «Confirma tu email en ObraMap» (Brevo, HTML + текст) з посиланням `/verificar.html?token=…`; токен `secrets.token_urlsafe(32)`, у БД тільки SHA-256 (`email_tokens`), діє `EMAIL_TOKEN_HOURS`=24, одноразовий. Сторінка робить POST (GET-посилання «клікали б» поштові сканери й палили токен) і прибирає токен з адресного рядка.
- Результати: успіх / протерміновано (кнопка «Enviar un enlace nuevo» працює і без входу — за протермінованим токеном) / невалідне або використане.
- «Reenviar» у банері: 1 раз на 2 хв, 5 на добу (лічиться по рядках у БД, переживає рестарт).
- Без підтвердження: карта й профілі — так; публікація, чат (REST + WebSocket закривається кодом 4403), пропозиції, прийняття, оплата, «Hecho», спір, онбординг Stripe — 403 на бекенді.
- Google-акаунти підтверджені автоматично; підтверджений парольний акаунт тепер зливається з Google (обидві сторони довели адресу), непідтверджений — ні (pre-hijacking).
- «Mi cuenta» → «Cambiar email» (пароль або CONFIRMAR): новий email в `pending_email`, старий працює до кліку; на старий — попередження, після зміни — лист «ha cambiado». Скасування робить старі посилання мертвими. Непідтверджений акаунт з опискою виправляє email так само.
- Міграція позначає всіх існуючих користувачів підтвердженими; seed — теж (+ `admin@demo.es`).
- **Знайдені баги:** (1) `ADMIN_EMAILS` перевірявся без підтвердження email → будь-хто міг зареєструвати адресу адміна раніше за нього й вирішувати спори; тепер адмін = адреса зі списку **і** підтверджена. (2) pytest слав справжні листи через Brevo, бо dev `.env` має ключ → conftest вимикає провайдера (усе в OUTBOX).
- Тести: `tests/test_verification.py` (12).

## Блок 2 — Адмін-сторінка спорів ✅
- Бекенд `api/admin.py` (`/api/admin/*`, `require_admin` на кожному: 401/403): список з фільтрами/пошуком/сортуванням за терміновістю, статистика (відкриті, заблоковані гроші, вирішено за 30 днів), лічильник для меню, деталі (хронологія: робота, пропозиція, оплата, вебхуки Stripe — тепер `stripe_events.payment_id`, «Hecho», спір, рішення, дії адміна), чат тільки для читання з фото (кожен перегляд → журнал), точні суми рішення (комісія Stripe з balance transaction, платить ObraMap), блок дій під час чарджбека, результат won/lost і стан reversal (`amount_reversed` з Stripe), дедлайн доказів `evidence_details.due_by`.
- Рішення: повторне підтвердження (пароль / CONFIRMAR), обов'язковий коментар ≥10 символів, row-lock job→payment (подвійний клік / дві вкладки → одна дія, друга 409), повторне рішення неможливе. Системне повідомлення в чаті й лист обом із сумою та коментарем.
- `admin_actions` — тригер БД забороняє UPDATE/DELETE (і в міграції, і в create_all для тестів).
- Старі `/api/payments/admin/*` прибрано (обходили б повторне підтвердження).
- Фронт: `admin.html`, `js/admin.js`, `css/admin.css` (субагент), посилання «⚖️ Admin» з лічильником тільки для адмінів.
- Тести: `tests/test_admin.py` (11), переписані адмінські сценарії в `test_payments_scenarios.py`. pytest: **235 passed**.

## Блок 3 — Тести ✅ (коміт 452c5c7)
- pytest 235 passed; E2E 21 passed, серед них новий `test_admin_e2e.py` (адмін на 375 px: «Devolver» 33,33 € і «Pagar» 25,00 € → 22,50 € майстру, суми перевірені в Stripe). `stripe listen` і локальний сервер після тестів зупинені.
- Знайдено в E2E: хелпер запису в dev-базу писав у `obramap_test` (батьківський conftest перемикає engine) і падав через event loop Playwright → власний engine в окремому потоці.

## Блок 4 — Деплой ✅ (452c5c7, 29.11.2026)
- `ADMIN_EMAILS` на сервері вже містив Gmail власника → `.env` не змінювався.
- `deploy.sh`: міграція 0014, health ok (одна 502 під час старту контейнера). Логи api/worker без помилок і 500.
- Smoke: `/`, `/admin.html`, `/verificar.html`, нові js/css → 200, CSP на місці; `/api/admin/disputes` без входу → 401; старий `/api/payments/admin/disputes` → 404; невалідний токен → 400; у БД 3/3 активних акаунтів підтверджені, акаунт адміна підтверджений.
- Чекає власника: реєстрація з Gmail-адресою «+smoke» → лист приходить → посилання працює; `admin.html` з телефона; 403 для звичайного акаунта (агент не може підставляти особисту адресу в команди).

---

# Прогрес сесії 29.11.2026 — приватність, cookies, сесії, CSP, пошта

Журнал на випадок, якщо сесія обірветься. Кожен блок: що зроблено → тести → коміт.

## Блок 1 — Cookies (RGPD + LSSI-CE + AEPD) ✅
- `frontend/js/consent.js`: банер (Aceptar todo / Rechazar todo однаково помітні / Configurar), модалка з 4 категоріями (necesarias заблоковані, решта вимкнені), cookie `obramap_consent` на 12 міс. (`v`, `t`, `c`), нова `POLICY_VERSION` → банер знову; при відкликанні необов'язкові cookies видаляються (`purge`). «Configurar cookies» у футері кожної сторінки (`ui.js`), футер і банер додані на юридичні сторінки.
- Журнал згод `consent_logs` (міграція 0012): user_id, версія, категорії, дата, User-Agent, IP без останнього октету; пишеться при виборі (`POST /api/consent`) і при вході/реєстрації, якщо вибір зроблено анонімно. Зберігається 3 роки (чистить worker).
- Self-host: шрифти Inter/Syne (`frontend/fonts/`, variable woff2, OFL) і Leaflet 1.9.4 + markercluster 1.5.3 (`frontend/vendor/leaflet/`). До згоди сторонній запит лише один: тайли tile.openstreetmap.org (без cookies), описано в cookies.html.
- Inline `<script type="module">` замінено на `js/main.js` (вибір контролера за `<body data-page>`), для CSP.
- cookies.html: таблиця реальних cookies (назва, власна/стороння, призначення, тривалість, категорія); privacidad.html: згоди, журнал, видалення акаунта, Brevo.
- Тести: `tests/test_privacy.py` (9).

## Блок 2 — Дані користувача ✅ (+ відкликання JWT з блоку 3)
- Реєстрація (email і Google): обов'язковий чекбокс Términos + Privacidad (`terms_version`, `terms_accepted_at`), окремий необов'язковий «novedades» (`newsletter`). Google: нові акаунти тільки з вкладки «Crear cuenta» з галочкою (`?terms=1`), інакше popup пояснює.
- «Recordarme»: з галочкою cookie 30 днів (`REMEMBER_DAYS`), без — сесійна cookie, JWT 2 год. Зміна ролі зберігає тривалість (`rem` у JWT).
- «Mi cuenta» у dashboard (`js/account.js`): сповіщення (нові повідомлення / нагадування, увімкнені за замовчуванням), «Descargar mis datos» (`GET /api/account/export`, 5/год, без хешу, токенів, Stripe id, чужих даних), «Cerrar todas las sesiones», «Eliminar mi cuenta» (`POST /api/account/delete`: пароль або «ELIMINAR» для Google; блок при held/disputed/pending-in-progress/відкритому спорі; анонімізація, платежі лишаються, email → `deleted-N@deleted.invalid`).
- Відкликання JWT: `jti` + `tv` (token_version) у токені, таблиця `revoked_tokens`, одна перевірка `session_user()` для HTTP і WebSocket; logout → jti, logout-all / зміна пароля (`POST /api/auth/password`) / видалення → token_version+1; живі WS закриваються кодом 4401.
- Знайдені баги: (1) `accept_terms` не перевірявся, якщо поле не передане (pydantic не валідує default) → `validate_default`; (2) екранування `<` у JSON popup Google губилось; (3) статика без Cache-Control → після деплою браузер міг тримати старий auth.js → тепер `no-cache` (ETag) для html/js/css.
- Міграція 0013. Тести: `tests/test_account.py` (16), оновлені Google-тести.

## Блок 3 — CSP, заголовки, чарджбек ✅
- CSP у застосунку (`main.py`, один заголовок для dev/тестів/проду): `script-src 'self'`, `frame-ancestors 'none'`, тайли OSM, свій wss, `form-action` + checkout.stripe.com + accounts.google.com, `report-uri /api/csp-report`. Плюс Permissions-Policy, nosniff, Referrer-Policy, X-Frame-Options.
- Перевірено локально: спершу `CSP_REPORT_ONLY=true` — обхід усіх сторінок (карта, профіль, панель, чат з WS, юридичні, 404, popup Google) → 0 звітів (тестове порушення доходить у лог); потім enforce → 0 помилок CSP у консолі.
- Google popup без inline-скрипта (`js/oauth-popup.js`).
- Програний чарджбек після transfer → автоматичний transfer reversal; якщо Stripe відмовив — `log.error` + ручна процедура в README.
- Тести: CSP/заголовки/кеш/csp-report у `test_privacy.py`, 2 нові сценарії чарджбеку. Разом 200 passed.

## Блок 4 — Пошта через HTTP API (код) ✅, ключ — чекаю
- Умови (29.11.2026): Brevo Free — 300 листів/день, API `POST /v3/smtp/email`, відправник = підтверджений Gmail без домену. Resend Free — без підтвердженого домену доставляє лише на власну адресу → у TODO після покупки домену.
- `EMAIL_PROVIDER=brevo|smtp`, `BREVO_API_KEY`; таймаут 15 с, 3 спроби (мережа/429/5xx), 4xx не повторюється, ключ не логується, відправка у фоні; `*.invalid` (видалені) не отримують нічого.
- Шаблони іспанською (HTML + текст, посилання «Configurar avisos»): реєстрація, нове повідомлення (≤1/15 хв на розмову), нова пропозиція, оплата зарезервована (майстру і клієнту), «Hecho», нагадування 48 год / 72–144 год, спір відкрито / вирішено, виплата, повернення.
- Відписка: `notify_messages` (повідомлення + пропозиції), `notify_reminders`; оплата/спори — завжди.
- Знайдено: стан «онлайн» у хабі протікав між тестами (id перезапускаються) → `hub.reset()` у фікстурі.
- Тести: `tests/test_email.py` (11). Разом 211 passed.

## Блок 5 — Фінальні тести ✅
- pytest: 212 passed (було 167). E2E (локальний сервер + `stripe listen`, test mode): 20 passed = 14 оплати + 6 нових приватності (`tests/e2e/test_privacy_e2e.py`). `stripe listen` і сервер після тестів зупинені.
- E2E-контексти оплати отримують cookie згоди, інакше банер перекривав би кнопки.
- Worker чистить прострочені `revoked_tokens` і старі `consent_logs`.
- Оновлено `docs/PAYMENT_TESTS.md`, `TODO.md`.

## Блок 6 — Деплой ✅ (76f2d07, 29.11.2026 18:45 UTC)
- Ключ Brevo перенесено в `/opt/obramap/.env` через stdin (не в командному рядку): довжина 89 = 89, sha256 збігається; `EMAIL_PROVIDER=brevo`; `.env` 600; бекап `.env.bak-YYYYMMDD-HHMM` поруч (теж 600).
- `deploy.sh`: міграції 0012–0013, health ok (одна 502 під час старту контейнера).
- Тестовий лист з контейнера api через Brevo: HTTP 201, у Gmail — у «Вхідних» (не спам), відправник `…@…brevosend.com` від імені Gmail.
- Smoke: усі сторінки 200, 404 для неіснуючої; CSP/HSTS/nosniff/Permissions-Policy/Referrer-Policy у відповіді; 0 запитів до Google Fonts/unpkg; банер на першому візиті, до згоди лише тайли OSM; консоль наших сторінок без помилок; /api/auth/me, /api/account/export без cookie → 401; підроблений токен → 401; WS без cookie → 403; реєстрація без згоди → 422; Google login → сторінка Google з правильним redirect_uri. Контейнери без рестартів, api 107 MiB / 512.
- Не перевірено на проді (потрібен вхід паролем або Google у твоєму акаунті): вхід, вихід зі старим токеном, чат — покрито pytest + E2E локально.
