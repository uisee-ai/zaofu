"""Serve browser icons before the dashboard's HTML catch-all route."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse


def register_favicon_routes(app: FastAPI, assets: Path | None) -> None:
    @app.api_route("/favicon.ico", methods=["GET", "HEAD"], include_in_schema=False)
    def favicon() -> FileResponse:
        # Login and the bundled dashboard also run without a Vite build.
        return FileResponse(Path(__file__).with_name("static") / "favicon.ico", media_type="image/x-icon")

    def legacy_icon(size: int) -> FileResponse:
        if assets is not None:
            icon = assets / f"zaofu-steed-{size}.png"
            if icon.is_file():
                return FileResponse(icon, media_type="image/png")
        return favicon()

    @app.api_route("/zaofu_fav.png", methods=["GET", "HEAD"], include_in_schema=False)
    def legacy_favicon() -> FileResponse:
        return legacy_icon(32)

    @app.api_route("/zaofu.png", methods=["GET", "HEAD"], include_in_schema=False)
    def legacy_touch_icon() -> FileResponse:
        return legacy_icon(180)
