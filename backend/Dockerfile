# Production image (build context = project root: needs backend/ and frontend/)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN useradd --create-home --uid 1000 app
WORKDIR /app/backend

COPY backend/requirements.txt .
RUN pip install -r requirements.txt

COPY backend/ /app/backend/
COPY frontend/ /app/frontend/
# volumes mount here; created in the image so they inherit the app user's ownership
RUN mkdir -p uploads chat_uploads && chown -R app:app /app
USER app

EXPOSE 8000
# 1 worker on purpose: the chat hub, presence and rate limiter live in process memory.
# Proxy headers: uvicorn trusts only 127.0.0.1 (healthcheck); the visitor IP behind Caddy is resolved by the app
# (core/security.client_ip, TRUSTED_PROXIES), which reads X-Forwarded-For only from the proxy. Never "*":
# then any peer could pick its own IP and dodge the login/registration limits.
CMD ["gunicorn", "app.main:app", "-k", "uvicorn.workers.UvicornWorker", "-w", "1", \
     "-b", "0.0.0.0:8000", "--timeout", "60", "--graceful-timeout", "20", \
     "--forwarded-allow-ips", "127.0.0.1", "--access-logfile", "-"]
