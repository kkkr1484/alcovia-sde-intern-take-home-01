"""Replay every example in data/sample_calls.json, each against fresh data, and compare with the expected response."""

import json

import pytest

from app.store import DEFAULT_DATA_DIR
from app.tools import TOOLS

SAMPLES = json.loads((DEFAULT_DATA_DIR / "sample_calls.json").read_text(encoding="utf-8"))
EXACT_SAMPLES = [s for s in SAMPLES if s["tool"] != "search_faqs"]


@pytest.mark.parametrize("sample", EXACT_SAMPLES, ids=lambda s: s["tool"])
def test_sample_matches_exactly(client, sample):
    # Exact equality also checks key names, null-vs-missing fields and the +05:30 time format.
    # Generated ids match too (T-0001, FB-0001) because each test starts with an empty action log.
    response = client.post(f"/tools/{sample['tool']}", json=sample["request"])
    assert response.status_code == 200
    assert response.json() == sample["response"]


def test_search_faqs_sample_puts_expected_entry_first(client):
    # The sample's note: the right entry must come first; other relevant entries after it are fine.
    sample = next(s for s in SAMPLES if s["tool"] == "search_faqs")
    body = client.post("/tools/search_faqs", json=sample["request"]).json()
    assert body["ok"] is True
    assert body["data"]["results"][0] == sample["response"]["data"]["results"][0]


def test_every_tool_has_a_sample():
    assert {s["tool"] for s in SAMPLES} == set(TOOLS)
