# Прогрес сесії 29.11.2026 — приватність, cookies, сесії, CSP, пошта

Журнал на випадок, якщо сесія обірветься. Кожен блок: що зроблено → тести → коміт.

## Блок 1 — Cookies (RGPD + LSSI-CE + AEPD) ✅
- `frontend/js/consent.js`: банер (Aceptar todo / Rechazar todo однаково помітні / Configurar), модалка з 4 категоріями (necesarias заблоковані, решта вимкнені), cookie `obramap_consent` на 12 міс. (`v`, `t`, `c`), нова `POLICY_VERSION` → банер знову; при відкликанні необов'язкові cookies видаляються (`purge`). «Configurar cookies» у футері кожної сторінки (`ui.js`), футер і банер додані на юридичні сторінки.
- Журнал згод `consent_logs` (міграція 0012): user_id, версія, категорії, дата, User-Agent, IP без останнього октету; пишеться при виборі (`POST /api/consent`) і при вході/реєстрації, якщо вибір зроблено анонімно. Зберігається 3 роки (чистить worker).
- Self-host: шрифти Inter/Syne (`frontend/fonts/`, variable woff2, OFL) і Leaflet 1.9.4 + markercluster 1.5.3 (`frontend/vendor/leaflet/`). До згоди сторонній запит лише один: тайли tile.openstreetmap.org (без cookies), описано в cookies.html.
- Inline `<script type="module">` замінено на `js/main.js` (вибір контролера за `<body data-page>`), для CSP.
- cookies.html: таблиця реальних cookies (назва, власна/стороння, призначення, тривалість, категорія); privacidad.html: згоди, журнал, видалення акаунта, Brevo.
- Тести: `tests/test_privacy.py` (9).
