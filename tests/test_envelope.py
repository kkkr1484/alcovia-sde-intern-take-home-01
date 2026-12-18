"""Whatever a client sends, the reply keeps the {ok, data} / {ok, error:{code, message}} shape."""

import re

import pytest

from tests.conftest import ALLOWED_CODES, error_code


def assert_error(response, code: str, status: int = 200):
    assert response.status_code == status
    body = response.json()
    assert body["ok"] is False and set(body["error"]) == {"code", "message"}
    assert body["error"]["code"] == code and body["error"]["code"] in ALLOWED_CODES
    assert body["error"]["message"]


@pytest.mark.parametrize(
    "raw",
    [b"{not json", b"", b"[]", b'"text"'],
    ids=["broken-json", "empty-body", "json-list", "json-string"],
)
def test_malformed_body_is_invalid_request(client, raw):
    response = client.post("/tools/list_students", content=raw, headers={"content-type": "application/json"})
    assert_error(response, "invalid_request")


@pytest.mark.parametrize(
    "body",
    [
        {"role": "parent", "args": {}},  # no caller_id
        {"caller_id": "P001", "args": {}},  # no role
        {"caller_id": "P001", "role": "parent", "args": None},
        {"caller_id": "P001", "role": "parent", "args": ["ST001"]},
    ],
    ids=["missing-caller", "missing-role", "null-args", "list-args"],
)
def test_bad_envelope_fields_are_invalid_request(client, body):
    assert_error(client.post("/tools/list_students", json=body), "invalid_request")


def test_args_may_be_omitted_for_tools_without_required_args(client):
    assert client.post("/tools/list_students", json={"caller_id": "P001", "role": "parent"}).json()["ok"] is True


def test_invalid_role_is_invalid_request(call):
    assert error_code(call("list_students", "ST001", "student")) == "invalid_request"


def test_spoofed_role_is_forbidden(call):
    assert error_code(call("list_students", "P001", "coach")) == "forbidden"


def test_unknown_tool_is_404_not_found(client):
    response = client.post("/tools/delete_student", json={"caller_id": "P001", "role": "parent", "args": {}})
    assert_error(response, "not_found", status=404)


def test_unknown_route_is_404_not_found(client):
    assert_error(client.get("/admin"), "not_found", status=404)


def test_unknown_post_route_is_404_not_found(client):
    assert_error(client.post("/does-not-exist", json={}), "not_found", status=404)


def test_explorer_page_is_served_at_root(client):
    response = client.get("/")
    assert response.status_code == 200 and response.headers["content-type"].startswith("text/html")
    assert "Alcovia assistant tools" in response.text


def test_explorer_page_loads_nothing_from_other_sites(client):
    # Self-contained: no CDN scripts, stylesheets or fonts. The only absolute URL is the GitHub link.
    page = client.get("/").text
    assert "<script src" not in page and "<link" not in page and "@import" not in page
    assert re.findall(r"https?://[^\s\"'<>]+", page) == ["https://github.com/kkkr1484/alcovia-sde-intern-take-home-01"]


def test_explorer_page_is_not_in_the_api_schema(client):
    assert "/" not in client.get("/openapi.json").json()["paths"]


def test_wrong_method_is_405_invalid_request(client):
    assert_error(client.get("/tools/list_students"), "invalid_request", status=405)


def test_unknown_argument_is_rejected(call):
    # A manipulated model must not be able to smuggle identity or extra filters into args.
    body = call("list_sessions", "P001", "parent", student_id="ST001", caller_id="C01")
    assert error_code(body) == "invalid_request"
    assert "caller_id" in body["error"]["message"]


def test_missing_required_argument_names_the_field(call):
    body = call("get_roadmap", "P001", "parent")
    assert error_code(body) == "invalid_request" and "student_id" in body["error"]["message"]


def test_wrong_argument_type_is_invalid_request(call):
    assert error_code(call("get_roadmap", "P001", "parent", student_id=1)) == "invalid_request"


# --- GET /tools -----------------------------------------------------------------------------------

def test_catalogue_lists_every_tool_with_description_and_schema(client):
    tools = client.get("/tools").json()["tools"]
    assert {t["name"] for t in tools} == {
        "list_students", "get_roadmap", "list_sessions", "get_progress", "search_faqs",
        "reschedule_session", "escalate_to_coach", "log_feedback",
    }
    for tool in tools:
        assert set(tool) == {"name", "description", "input_schema"}
        assert len(tool["description"]) > 200
        assert tool["input_schema"]["type"] == "object"
        assert tool["input_schema"]["additionalProperties"] is False


def test_catalogue_schema_uses_public_argument_names(client):
    tools = {t["name"]: t for t in client.get("/tools").json()["tools"]}
    progress = tools["get_progress"]["input_schema"]
    assert set(progress["properties"]) == {"student_id", "from", "to"}
    assert progress["required"] == ["student_id"]
    assert tools["list_sessions"]["input_schema"]["properties"]["status"]["anyOf"][0]["enum"] == ["upcoming", "past"]


def test_every_description_explains_its_error_codes(client):
    for tool in client.get("/tools").json()["tools"]:
        assert "invalid_request" in tool["description"], tool["name"]
        if tool["name"] not in ("list_students", "search_faqs"):
            assert "forbidden" in tool["description"] and "not_found" in tool["description"], tool["name"]
