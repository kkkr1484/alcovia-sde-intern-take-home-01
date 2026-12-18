import pytest
from fastapi.testclient import TestClient

from app.main import create_app
from app.store import Store

ALLOWED_CODES = {"forbidden", "not_found", "invalid_request", "needs_clarification"}


@pytest.fixture(scope="session", autouse=True)
def data_folder_is_never_modified():
    """Snapshot data/ before the whole test run and fail if any test or tool changed a single byte."""
    from app.store import DEFAULT_DATA_DIR

    def snapshot():
        return {path.name: path.read_bytes() for path in sorted(DEFAULT_DATA_DIR.iterdir())}

    before = snapshot()
    yield
    assert snapshot() == before, "a file in data/ was modified during the test run"


@pytest.fixture(autouse=True)
def isolated_logs(tmp_path, monkeypatch):
    """Every test writes its action log and trace log to a temporary folder, never the real ones."""
    monkeypatch.setenv("ALCOVIA_ACTIONS_LOG", str(tmp_path / "actions_log.jsonl"))
    monkeypatch.setenv("ALCOVIA_TRACE_LOG", str(tmp_path / "logs" / "trace.jsonl"))
    return tmp_path


@pytest.fixture
def store() -> Store:
    """A fresh store per test: the real data/ folder (read-only) plus an empty temporary action log."""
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
