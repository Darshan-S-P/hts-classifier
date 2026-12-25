import os

import pytest

if not os.getenv("DATABASE_URL"):
    pytest.skip("needs the service's settings", allow_module_level=True)

from fastapi.routing import APIRoute  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from main import app  # noqa: E402

client = TestClient(app)
ROUTES = [(m, r.path.replace("{document_id}", "0")) for r in app.routes if isinstance(r, APIRoute) for m in r.methods
          if r.path not in ("/app.css", "/opening.js", "/favicon.svg")]  # only the look, no data


@pytest.mark.parametrize("method,path", ROUTES)
def test_every_route_needs_its_password(monkeypatch, method, path):
    monkeypatch.setenv("APP_PASSWORD", "app")
    monkeypatch.setenv("UPDATE_PASSWORD", "update")
    other = "app" if "/update" in path else "update"
    for auth in (None, ("x", ""), ("x", other)):
        assert client.request(method, path, auth=auth, headers={"X-HTS-Update": "1"}).status_code == 401
    monkeypatch.delenv("APP_PASSWORD")
    monkeypatch.delenv("UPDATE_PASSWORD")
    assert client.request(method, path, auth=("x", "")).status_code == 503
