"""Check browser icons against the real static mounts and SPA fallback."""
from pathlib import Path
from shutil import copyfile
from struct import unpack_from

import pytest

pytest.importorskip("fastapi")
pytest.importorskip("httpx")

from fastapi.testclient import TestClient

from zf.web import server

WEB = Path(__file__).resolve().parents[1] / "web"
PUBLIC = WEB / "public"


def test_favicon_sizes_and_legacy_urls(tmp_path, monkeypatch):
    # Vite copies public/ to the root of dist/ without renaming its contents.
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    copyfile(WEB / "index.html", dist / "index.html")
    for icon in (PUBLIC / "assets").glob("zaofu-steed-*.png"):
        copyfile(icon, dist / "assets" / icon.name)
    monkeypatch.setattr(server, "_REACT_DIST_DIR", dist)
    with TestClient(server.create_app(tmp_path / "state"), follow_redirects=False) as client:
        page = client.get("/projects/example").text
        for size in (16, 32, 48, 180):
            url = f"/assets/zaofu-steed-{size}.png"
            rel = "apple-touch-icon" if size == 180 else "icon"
            assert f'rel="{rel}"' in page and f'sizes="{size}x{size}" href="{url}"' in page
            response = client.get(url)
            assert response.status_code == 200
            assert response.headers["content-type"] == "image/png"
            assert response.content.startswith(b"\x89PNG\r\n\x1a\n")
            assert unpack_from(">II", response.content, 16) == (size, size)
        for legacy, size in [("/zaofu_fav.png", 32), ("/zaofu.png", 180)]:
            response = client.get(legacy)
            assert response.status_code == 200
            assert response.headers["content-type"] == "image/png"
            assert response.content == client.get(f"/assets/zaofu-steed-{size}.png").content
        assert client.get("/assets/missing.png").status_code == 404


def test_favicon_is_packaged_even_without_react_dist(tmp_path, monkeypatch):
    monkeypatch.setattr(server, "_REACT_DIST_DIR", tmp_path / "no-dist")
    with TestClient(server.create_app(tmp_path / "state"), follow_redirects=False) as client:
        assert 'href="/favicon.ico"' in client.get("/").text
        icon = client.get("/favicon.ico")
        assert icon.status_code == 200
        assert icon.headers["content-type"] == "image/x-icon"
        assert icon.content == (PUBLIC / "favicon.ico").read_bytes()
        assert unpack_from("<HHH", icon.content) == (0, 1, 3)
        for index, size in enumerate((16, 32, 48)):
            width, height, length, offset = unpack_from("<BB6xII", icon.content, 6 + index * 16)
            assert width == height == size
            png = PUBLIC / "assets" / f"zaofu-steed-{size}.png"
            assert icon.content[offset:offset + length] == png.read_bytes()
