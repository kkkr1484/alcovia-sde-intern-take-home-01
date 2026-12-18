# Alcovia assistant tools

The HTTP tool layer an AI assistant calls to answer teens, parents and coaches and act for them. Privacy and programme rules are enforced in code, not left to the model.

## Run

Needs Python 3.11+:

```bash
pip install -r requirements.txt && python -m uvicorn app.main:app --port 8000
```

(On Windows PowerShell 5.1, use `;` instead of `&&`.)

`POST /tools/{name}` runs a tool, `GET /tools` lists the 8 tools with descriptions and argument schemas, and `POST /reset` restores the data and empties `actions_log.jsonl`. `GET /` is a small static page for trying the tools by hand. Tests: `python -m pytest -q`.

## How a call flows

```
POST /tools/{name} ─► main.py: envelope + error mapping (always 200, except unknown tool → 404)
        │
        ├─► policy.resolve_caller ─────── unknown id or wrong role → forbidden
        ├─► schemas: validate args ────── unknown or bad fields → invalid_request
        └─► tools.py handler ─► policy.require_student ◄── the single access check
                 │
                 ├─ reads:   store.py (clean data in memory; phones, emails, internal notes never loaded)
                 └─ actions: check every rule ─► append to actions_log.jsonl ─► update memory
                             (on startup the log is replayed, so changes survive a restart)
        every call ─► logs/trace.jsonl (request id, tool, role, ids, result, latency; no text)
```

## Key decisions

The full data audit and every assumption are in [DECISIONS.md](DECISIONS.md).

- **Fixed clock:** "now" comes from `meta.json`, and times are compared in IST, so S007 (stored in UTC, 11:30 IST) counts as upcoming.
- **Privacy by construction:** contact details and internal notes (one holds a prompt injection) are never loaded.
- **No guessing:** unrelated FAQ queries return `[]`, a missing roadmap is `not_found`, and two "Aarav"s are both returned for the model to ask about.
- **Newest policy wins:** F017 (12 hours' notice, 3 moves a month) replaces F002, F018 replaces F003, and F016's winter break blocks moves. Internal FAQs go to coaches only.
- **No LLM:** the brief scores the tool layer, so there is no agent loop, build step or database. The page at `/` is plain HTML that only calls the endpoints above.

## Tests: 259/259 pass

| File | What it covers | Tests |
|---|---|---:|
| test_samples | all 8 `sample_calls.json` calls, exact match | 9 |
| test_data_quirks | one test per problem found in the data | 17 |
| test_clock | time zones, date formats | 10 |
| test_policy | roles, spoofing, siblings, internal FAQs | 26 |
| test_envelope | malformed requests, 404/405, `GET /tools`, the `/` page | 24 |
| test_read_tools | the 5 read tools on real records | 46 |
| test_actions | reschedule rules at their boundaries, restart, reset, trace | 59 |
| test_privacy | 10 callers × every tool, student and session; no leaks | 57 |
| test_sequences | a full week of actions, restart, reset; paused and new students | 11 |

## How I used AI

- Claude Code read the brief and all of `data/` first and wrote a spec that I reviewed. Its spec cut what the brief doesn't reward (LLM loop, UI, database). We built one slice at a time, and I approved each before it was committed.
- I added requirements: every error (even 422/404/405) uses the response format, `reason` stays open text, and tests only write to temporary logs.
- We broke rules in the code on purpose to check the tests fail. One break survived and turned out to be harmless, because times are converted to IST when parsed.
- Real slips we caught: a test helper clashed with an argument named `caller_id`; FAQ search missed "winter holiday" until we added a small synonym list; and a smoke test left a server running until it was found and stopped.
