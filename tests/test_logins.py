import os
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import text

if not os.getenv("DATABASE_URL"):
    pytest.skip("needs the service's settings", allow_module_level=True)

from fastapi.routing import APIRoute  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from api.database.database import engine  # noqa: E402
from api.routers import login  # noqa: E402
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


def test_guessing_is_stopped(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "app")
    monkeypatch.setenv("UPDATE_PASSWORD", "update")
    monkeypatch.setenv("VERCEL", "1")
    get = lambda password, address: client.get("/", auth=("x", password), headers={"x-real-ip": address}).status_code

    def sql(command):
        with engine.begin() as conn:
            conn.execute(text(command))

    login.create_table()
    clean = "DELETE FROM login_failure WHERE address LIKE '192.0.2.%' OR address LIKE '2001:db8:%'"
    sql(clean)
    assert [get("update", "192.0.2.1") for _ in range(12)] == [401] * 12 and get("app", "192.0.2.1") == 200  # the other page's password
    assert "9 tries left" in client.get("/", auth=("x", "guess"), headers={"x-real-ip": "192.0.2.3"}).json()["detail"]
    with ThreadPoolExecutor(8) as pool:  # sent at the same time
        replies = list(pool.map(lambda i: get(f"guess{i}", "192.0.2.1"), range(30)))
    assert sorted(replies) == [401] * login.TRIES + [429] * 20
    monkeypatch.setattr(login, "_blocked", {})  # another server learns it from the database
    assert get("app", "192.0.2.1") == 429 and get("app", "192.0.2.2") == 200
    for i in range(login.TRIES):
        get("guess", f"2001:db8::{i + 1}")
    assert get("app", "2001:db8::ffff") == 429
    login._blocked.clear()
    sql("UPDATE login_failure SET at = at - interval '16 minutes' WHERE address = '192.0.2.1'")
    assert get("app", "192.0.2.1") == 200
    sql(clean)
