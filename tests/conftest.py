import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.store import Store

ALLOWED_CODES = {"forbidden", "not_found", "invalid_request", "needs_clarification"}


@pytest.fixture
def store() -> Store:
    """A fresh store per test, loaded from the real data/ folder (read-only)."""
    return Store.from_directory()


@pytest.fixture
def client(store) -> TestClient:
    return TestClient(create_app(store))


@pytest.fixture
def call(client):
    """call(tool, caller_id, role, **args) -> response JSON, asserting the envelope and HTTP 200."""

    def _call(tool: str, caller_id: str, role: str, /, **args) -> dict:
        response = client.post(f"/tools/{tool}", json={"caller_id": caller_id, "role": role, "args": args})
        assert response.status_code == 200
        body = response.json()
        if body["ok"]:
            assert set(body) == {"ok", "data"}
        else:
            assert set(body) == {"ok", "error"} and body["error"]["code"] in ALLOWED_CODES
        return body

    return _call


def error_code(body: dict) -> str:
    assert body["ok"] is False, body
    return body["error"]["code"]
