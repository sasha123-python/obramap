"""Frontend icons: every icon the pages reference exists as a small 64 px WebP served by us (no 256 px originals)."""

import re

from PIL import Image

from app.core.config import FRONTEND_DIR

ICONS = FRONTEND_DIR / "assets" / "icons"


def referenced_icons() -> set[str]:
    names = set()
    for f in list((FRONTEND_DIR / "js").glob("*.js")) + list(FRONTEND_DIR.glob("*.html")):
        src = f.read_text("utf-8")
        names |= set(re.findall(r"/assets/icons/([\w-]+(?:@2x)?)\.webp", src))
        names |= set(re.findall(r'\bicon:\s*"([\w-]+)"', src))  # CATEGORIES table
        names |= set(re.findall(r'\b(?:icon|iconNode|tlImg|ICON_SRC)\("([\w-]+)"', src))  # helpers
    return names


def test_every_referenced_icon_exists_small():
    names = referenced_icons()
    assert {
        "reformas",
        "otros",
        "obras",
        "profesionales",
        "cerca-de-mi",
        "mi-panel",
        "mensajes",
        "admin",
        "sin-disputas",
    } <= names
    for n in names:
        p = ICONS / f"{n}.webp"
        assert p.is_file(), n
        assert p.stat().st_size < 8_000, n
        with Image.open(p) as im:
            assert im.size == ((128, 128) if n.endswith("@2x") else (64, 64)), n


def test_no_png_originals_shipped():
    assert not list(ICONS.glob("*.png"))
    assert not (FRONTEND_DIR.parent / "_incoming_icons").exists()


def test_icons_served_as_webp():
    from fastapi.testclient import TestClient
    from app.main import app

    r = TestClient(app).get("/assets/icons/reformas.webp")
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
