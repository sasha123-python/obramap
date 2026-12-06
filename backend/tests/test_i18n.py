"""Multi-language (ES/EN/RU/CA): dictionary checker, profile language, localized emails.

The dictionary checker also runs on its own and lists every problem:
    cd backend; .\\.venv\\Scripts\\python -m tests.test_i18n
It fails when a language misses a key or has an extra one (at any depth, tour steps included), a value is
empty, {placeholders} differ from Spanish, a plural lacks a form the language needs (ru: one/few/many/other),
a key used in frontend HTML/JS is not in es.json, or a backend message has no code / no translation."""

import ast
import json
import re
from pathlib import Path

from app.core.config import FRONTEND_DIR
from app.core.messages import ERRORS, MESSAGES, SYSTEM, error_code
from app.services.email import OUTBOX
from tests.conftest import make_job, make_user, mailed_token

LANGS = ("es", "en", "ru", "ca")
PLURAL_FORMS = {
    "es": {"one", "other"},
    "en": {"one", "other"},
    "ca": {"one", "other"},
    "ru": {"one", "few", "many", "other"},
}
CLDR = {"zero", "one", "two", "few", "many", "other"}
APP_DIR = Path(__file__).resolve().parents[1] / "app"
# raised only at start-up / to the mail log, never shown to a user
INTERNAL = {
    "CORS_ORIGINS must list explicit origins, '*' is not allowed",
    "JWT_ALGORITHM must be HS256, HS384 or HS512",
    "JWT_SECRET must be at least 32 chars outside DEBUG",
    "BAN_HASH_SECRET must be at least 32 chars outside DEBUG",
    "TRUSTED_PROXIES must list explicit proxies, '*' would let anyone fake their IP",
}
# extra system codes built by the backend outside SYSTEM (rendered from params on the frontend)
EXTRA_SYS = {"info_summary"}


def load_dicts() -> dict[str, dict]:
    return {l: json.loads((FRONTEND_DIR / "i18n" / f"{l}.json").read_text(encoding="utf-8")) for l in LANGS}


def _is_plural(v) -> bool:
    return isinstance(v, dict) and v and set(v) <= CLDR and "other" in v


def flatten(d, prefix="") -> dict:
    """key path → string, or → dict of plural forms. Lists use the index: tour.client.0.title."""
    out = {}
    items = d.items() if isinstance(d, dict) else enumerate(d)
    for k, v in items:
        key = f"{prefix}{k}"
        if _is_plural(v) or not isinstance(v, (dict, list)):
            out[key] = v
        else:
            out.update(flatten(v, key + "."))
    return out


def _vars(v) -> set:
    texts = v.values() if isinstance(v, dict) else [v]
    return {m for t in texts if isinstance(t, str) for m in re.findall(r"\{(\w+)\}", t)}


def check_dictionaries(dicts: dict | None = None) -> list[str]:
    dicts = dicts or load_dicts()
    flat = {l: flatten(d) for l, d in dicts.items()}
    base = flat["es"]
    errs = []
    for l in LANGS:
        cur = flat[l]
        errs += [f"{l}: missing key {k}" for k in sorted(set(base) - set(cur))]
        errs += [f"{l}: extra key {k}" for k in sorted(set(cur) - set(base))]
        for k, v in cur.items():
            forms = v.values() if isinstance(v, dict) else [v]
            if any(not isinstance(x, str) or not x.strip() for x in forms):
                errs.append(f"{l}: empty value {k}")
            if k in base:
                if isinstance(base[k], dict) != isinstance(v, dict):
                    errs.append(f"{l}: {k} plural in one language and plain text in the other")
                elif isinstance(v, dict) and not PLURAL_FORMS[l] <= set(v):
                    errs.append(f"{l}: plural {k} needs forms {sorted(PLURAL_FORMS[l] - set(v))}")
                if k.split(".")[-1] != "target" and _vars(v) != _vars(base[k]):
                    errs.append(f"{l}: placeholders of {k} {sorted(_vars(v))} != es {sorted(_vars(base[k]))}")
        if l != "es" and "prevalece la versión en español" not in (cur.get("legal_note.banner") or ""):
            errs.append(f"{l}: legal_note.banner must keep the Spanish clause")
    return errs


_KEY_PATTERNS = [
    re.compile(r"""\b(?:t|tp|tRaw)\(\s*["']([\w.]+)["']"""),  # t("a.b"), tp("a.b", n)
    re.compile(r"""data-i18n(?:-[a-z]+)?=["']([\w.]+)["']"""),  # data-i18n="a.b", data-i18n-ph=…
]


def used_keys() -> dict[str, set[str]]:
    """Static keys referenced from frontend/*.html and frontend/js/*.js → files using them."""
    out: dict[str, set[str]] = {}
    for f in [*FRONTEND_DIR.glob("*.html"), *(FRONTEND_DIR / "js").glob("*.js")]:
        text = f.read_text(encoding="utf-8")
        for rx in _KEY_PATTERNS:
            for k in rx.findall(text):
                out.setdefault(k, set()).add(f.name)
    return out


def check_usage(dicts: dict | None = None) -> list[str]:
    dicts = dicts or load_dicts()
    es = dicts["es"]

    def has(key):
        node = es
        for part in key.split("."):
            if isinstance(node, list) and part.isdigit():
                node = node[int(part)] if int(part) < len(node) else None
            elif isinstance(node, dict):
                node = node.get(part)
            else:
                return False
        return node is not None

    errs = [
        f"es.json: key {k} used in {', '.join(sorted(files))} does not exist"
        for k, files in sorted(used_keys().items())
        if not has(k)
    ]
    errs += [f"es.json: errors.{c} missing (backend error code)" for c in ERRORS if not has(f"errors.{c}")]
    errs += [f"es.json: ok.{c} missing (backend message code)" for c in MESSAGES if not has(f"ok.{c}")]
    errs += [f"es.json: sys.{c} missing (system chat message)" for c in [*SYSTEM, *EXTRA_SYS] if not has(f"sys.{c}")]
    return errs


def raised_texts() -> set[str]:
    """Spanish literals in HTTPException(...) / ValueError(...) across backend/app (f-strings as templates)."""
    out = set()
    for p in APP_DIR.rglob("*.py"):
        for n in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if not isinstance(n, ast.Call):
                continue
            name = getattr(n.func, "id", None) or getattr(n.func, "attr", None)
            if name not in ("HTTPException", "ValueError"):
                continue
            for a in [*n.args, *(k.value for k in n.keywords if k.arg == "detail")]:
                if isinstance(a, ast.Constant) and isinstance(a.value, str):
                    out.add(a.value)
                elif isinstance(a, ast.JoinedStr):  # f"Máximo {n} fotos" → "Máximo 7 fotos"
                    out.add("".join(v.value if isinstance(v, ast.Constant) else "7" for v in a.values))
    return out - INTERNAL - {"Brevo HTTP 7: 7"}


def check_backend_codes() -> list[str]:
    return [
        f"backend: message without a code in app/core/messages.py: {t!r}"
        for t in sorted(raised_texts())
        if error_code(t)[0] is None
    ]


def all_problems() -> list[str]:
    dicts = load_dicts()
    return check_dictionaries(dicts) + check_usage(dicts) + check_backend_codes()


def test_dictionaries_have_same_keys_and_no_empty_values():
    assert check_dictionaries() == []


def test_every_used_key_and_backend_code_is_translated():
    assert check_usage() == []


def test_every_backend_message_has_a_code():
    assert check_backend_codes() == []


def test_checker_catches_problems():
    d = load_dicts()
    d["ru"]["nav"]["jobs"] = ""
    d["en"]["nav"]["zzz"] = "x"
    del d["ca"]["tour"]["client"][0]["title"]
    errs = check_dictionaries(d)
    assert "ru: empty value nav.jobs" in errs
    assert "en: extra key nav.zzz" in errs
    assert "ca: missing key tour.client.0.title" in errs
    assert error_code("Máximo 5 fotos") == ("pro_photos_max", {"n": "5"})


async def test_api_error_has_code_and_params(client):
    r = await client.get("/api/jobs/999999")
    assert r.status_code == 404 and r.json()["code"] == "job_not_found"
    r = await client.post("/api/auth/login", json={"email": "nobody@test.es", "password": "Wrong123"})
    assert r.json()["code"] == "bad_credentials"


if __name__ == "__main__":  # python -m tests.test_i18n
    problems = all_problems()
    print("\n".join(problems) or "i18n OK: es, en, ru, ca complete")
    raise SystemExit(1 if problems else 0)


async def test_user_language_register_and_update(client):
    # Register with lang="ru" → verification email goes in Russian
    r = await client.post(
        "/api/auth/register",
        json={
            "email": "ivan@test.es",
            "password": "Secret123",
            "name": "Ivan",
            "role": "client",
            "accept_terms": True,
            "lang": "ru",
        },
    )
    assert r.status_code == 202
    assert any("Подтвердите email" in m["Subject"] for m in OUTBOX if m["To"] == "ivan@test.es")

    # Verify and login → profile returns lang="ru"
    tok = mailed_token("ivan@test.es")
    assert (await client.post("/api/auth/verify-email", json={"token": tok})).status_code == 200
    me = (await client.post("/api/auth/login", json={"email": "ivan@test.es", "password": "Secret123"})).json()
    assert me["lang"] == "ru"

    # Update language to Catalan
    upd = await client.patch("/api/auth/me", json={"lang": "ca"})
    assert upd.status_code == 200
    assert upd.json()["lang"] == "ca"

    # Invalid language rejected
    bad = await client.patch("/api/auth/me", json={"lang": "de"})
    assert bad.status_code == 422


async def test_emails_sent_in_recipient_language(client):
    # Client prefers English
    await make_user(client, "en_cli@test.es", role="client", name="John")
    await client.patch("/api/auth/me", json={"lang": "en"})
    job = await make_job(client, title="Kitchen tiles")

    # Contractor prefers Catalan
    await make_user(client, "ca_pro@test.es", role="contractor", name="Marc")
    await client.patch("/api/auth/me", json={"lang": "ca"})
    await client.put(
        "/api/contractors/me",
        json={
            "headline": "Reformes",
            "bio": "10 anys",
            "categories": ["renovation"],
            "base_address": "Carrer de Mallorca 401",
            "district": "Eixample",
            "lat": 41.4036,
            "lng": 2.1744,
            "service_radius_km": 10,
        },
    )

    OUTBOX.clear()
    q = await client.post(
        f"/api/jobs/{job['id']}/quotes", json={"price_cents": 150000, "message": "Puc començar dilluns"}
    )
    assert q.status_code == 201
    # Client (EN) gets English email
    cli_mails = [m for m in OUTBOX if m["To"] == "en_cli@test.es"]
    assert cli_mails and "New estimate for" in cli_mails[-1]["Subject"]

    # Client accepts → contractor (CA) gets Catalan email
    OUTBOX.clear()
    await client.post("/api/auth/login", json={"email": "en_cli@test.es", "password": "Secret123"})
    acc = await client.post(f"/api/quotes/{q.json()['id']}/accept")
    assert acc.status_code == 200
    pro_mails = [m for m in OUTBOX if m["To"] == "ca_pro@test.es"]
    assert pro_mails and "acceptat" in pro_mails[-1]["Subject"].lower()
