# ObraMap

**Live:** [https://obramap.eu](https://obramap.eu)

A free, commission-free map-based platform for home renovation and construction jobs in Barcelona (like InfoJobs, built specifically for renovations). Clients post jobs directly on the map; local contractors discover nearby projects, chat in real time, and send non-binding estimates (*Presupuestos*). All agreements and payments happen directly between client and contractor off-platform.

---

## Screenshots

| Interactive Map & Job Feed | Job Detail Card |
| :---: | :---: |
| ![Home map](docs/screenshots/01-home-map.png) | ![Job detail](docs/screenshots/02-job-detail.png) |

| Real-Time Chat & Estimates | Admin Moderation & Analytics |
| :---: | :---: |
| ![Chat](docs/screenshots/03-chat.png) | ![Admin panel](docs/screenshots/04-admin-stats.png) |

<p align="center">
  <img src="docs/screenshots/05-mobile.png" alt="Mobile responsive view (375px)" width="320" />
</p>

---

## Key Features

- **Geospatial Search (PostGIS):** Interactive Leaflet map with marker clustering, category filters, radius search (`ST_DWithin`), approximate public coordinates (~110 m privacy rounding), and cached Nominatim geocoding.
- **Jobs & Contractor Profiles:** Multi-photo uploads (WebP full + thumbnail, EXIF/GPS stripped), contractor availability badge (*Disponible esta semana*, auto-resets after 7 days), favorites, and verified client reviews after job completion.
- **Real-Time Messenger:** WebSocket push notifications with HTTP polling fallback, estimate cards (*Presupuesto* → Accept / Reject → Work done → Confirm), saved replies, offer templates, private chat photo uploads, and offline email notifications.
- **Multilingual UI (4 Languages):** Full i18n in Spanish (`es`, primary), English (`en`), Russian (`ru`), and Catalan (`ca`), including CLDR pluralization, backend error code translation, localized emails, and an interactive onboarding tour.
- **SEO & Link Previews:** Dynamic `/sitemap.xml` (1 h cache), `robots.txt`, canonical tags, JSON-LD (`WebSite` + `Organization`), server-rendered metadata and HTML fallbacks for shared jobs and contractor profiles, and real `404` responses for deleted listings.

---

## Architecture

```mermaid
flowchart LR
    Browser["Browser (Vanilla JS ES Modules + Leaflet)"]
    Caddy["Caddy 2.8 (HTTPS, HTTP/3, Zero-Downtime Proxy)"]
    API["FastAPI + Gunicorn/Uvicorn (REST + WebSocket + SSR Meta)"]
    Worker["Background Worker (Reminders, Cleanup, Daily Stats)"]
    DB[("PostgreSQL 16 + PostGIS")]
    Mail["Brevo HTTP API / SMTP"]

    Browser <-->|HTTPS / WSS| Caddy
    Caddy <-->|lb_try_duration| API
    API <--> DB
    Worker <--> DB
    API -->|Background Tasks| Mail
    Worker -->|Reminders & Digests| Mail
```

---

## Tech Stack

- **Backend:** Python 3.12, FastAPI, SQLAlchemy 2 (async) + asyncpg, GeoAlchemy2, Alembic, Pydantic v2
- **Database:** PostgreSQL 16 + PostGIS 3.4
- **Frontend:** Vanilla HTML5, CSS3, ES Modules (zero build step, zero frameworks), self-hosted fonts (`Syne`, `Inter`) & Leaflet 1.9 + MarkerCluster
- **Realtime & Auth:** WebSockets, PyJWT (`httpOnly` cookies), Argon2id password hashing, Authlib Google OAuth 2.0
- **Infrastructure:** Docker Compose, Caddy 2.8 (automatic Let's Encrypt TLS), zero-downtime rolling API deploys, daily automated backups

---

## Security & Privacy

- **Session Security:** JWT stored exclusively in `httpOnly`, `SameSite=Lax` cookies with per-token `jti` revocation (`revoked_tokens`) and account-wide `token_version` invalidation across HTTP and WebSocket connections.
- **Abuse Prevention:** Per-IP and per-account rate limiting, progressive login lockout, neutral 202 responses on sign-up/password-reset (no account-enumeration oracle), and cross-device one-time email verification tokens (SHA-256 hashed).
- **Strict CSP & Headers:** `script-src 'self'` (zero inline JS), `frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, `HSTS`, and self-hosted static assets (no third-party trackers before cookie consent).
- **Moderation & RGPD:** User reporting queue (`/admin.html`), 3-strike warning system with automatic permanent ban, HMAC-SHA256 banned-email blocking with account anonymization, append-only `admin_actions` audit log (protected by a PostgreSQL trigger), RGPD data export, and self-service account deletion.

---

## Testing

- **Backend (`pytest` + `httpx`):** **215 automated tests** covering auth, security audit regressions, geolocation, quotes, WebSockets, moderation, privacy/RGPD, i18n key parity across all 4 languages, and SEO (`robots.txt`, `sitemap.xml`, canonicals, 404s).
- **End-to-End (`Playwright`):** **14 browser tests** (desktop & 375 px mobile) verifying full deal flows, admin moderation, CSP cleanliness, cookie consent, onboarding tour, and cross-device email verification auto-login.

---

## Run Locally

**Prerequisites:** Docker Desktop (for PostGIS) and Python 3.12.

```bash
# 1. Configure environment
cp .env.example .env
# Generate a JWT_SECRET and set it in .env:
python -c "import secrets; print(secrets.token_hex(32))"

# 2. Start PostgreSQL + PostGIS (creates obramap and obramap_test)
docker compose up -d

# 3. Install backend dependencies, migrate, seed demo data, and run
cd backend
python -m venv .venv
# Windows: .\.venv\Scripts\activate   |   macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
alembic upgrade head
python seed.py
uvicorn app.main:app --port 8000
```

Open [http://localhost:8000](http://localhost:8000) (the same server serves both API and frontend).

**Demo accounts** (password `Demo1234`): `cliente@demo.es` (client), `pro1@demo.es` … `pro4@demo.es` (contractors), `admin@demo.es` (admin when listed in `ADMIN_EMAILS`).

### Running Tests

```bash
cd backend
pytest -q

# Optional Playwright E2E (with local uvicorn running on :8000 and ADMIN_EMAILS=admin@demo.es)
E2E=1 pytest tests/e2e -m e2e -v
```
