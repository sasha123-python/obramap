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
