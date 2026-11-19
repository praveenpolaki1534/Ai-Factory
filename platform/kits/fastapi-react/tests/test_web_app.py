"""The built web app served by the API process (FRONTEND_DIST): the end-to-end tests in e2e/ and
demo recordings open the screens and call the API on one origin."""

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.main import mount_frontend


def test_the_web_app_is_served_beside_the_api(tmp_path: Path) -> None:
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<div id=root></div>", encoding="utf-8")
    (tmp_path / "assets" / "app.js").write_text("console.log(1)", encoding="utf-8")
    application = FastAPI()

    @application.get("/api/v1/ping")
    def ping() -> dict[str, str]:
        return {"pong": "yes"}

    assert mount_frontend(application, str(tmp_path))
    client = TestClient(application)
    assert client.get("/api/v1/ping").json() == {"pong": "yes"}  # the API first
    assert client.get("/assets/app.js").text == "console.log(1)"
    # The web app's own routes open directly; an unknown API path stays an API 404.
    assert client.get("/orders/42").text == "<div id=root></div>"
    assert client.get("/").text == "<div id=root></div>"
    assert client.get("/api/v1/missing").status_code == 404
    # Nothing outside the build is served.
    (tmp_path.parent / "secret.txt").write_text("no", encoding="utf-8")
    assert client.get("/../secret.txt").text == "<div id=root></div>"


def test_a_missing_build_is_not_served(tmp_path: Path) -> None:
    application = FastAPI()
    assert not mount_frontend(application, str(tmp_path / "dist"))
    assert TestClient(application).get("/").status_code == 404
