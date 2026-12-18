"""HTTP layer: routes, the response envelope, and turning every error into one of the four codes.

HTTP status: every tool outcome (ok or refused, including a malformed body) is 200 with the envelope;
an unknown tool name is 404 not_found; other unknown routes keep their HTTP status but use the envelope too.
"""

import threading
import time
import uuid
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.errors import ErrorCode, ToolError
from app.policy import ROLES, resolve_caller
from app.schemas import DESCRIPTIONS, ToolRequest
from app.store import Store
from app.tools import TOOLS
from app.trace import TraceLog, default_trace_path

EXPLORER_PAGE = Path(__file__).resolve().parent / "static" / "index.html"


def ok(data: dict) -> JSONResponse:
    return JSONResponse({"ok": True, "data": data})


def fail(code: ErrorCode, message: str, status_code: int = 200) -> JSONResponse:
    return JSONResponse({"ok": False, "error": {"code": code, "message": message}}, status_code=status_code)


def describe_validation_errors(errors: list[dict], drop_prefix: str = "") -> str:
    """Pydantic errors as one readable line, e.g. "args.status: Input should be 'upcoming' or 'past'"."""
    parts = []
    for error in errors:
        location = [str(part) for part in error["loc"] if str(part) != drop_prefix]
        parts.append(f"{'.'.join(location) or 'body'}: {error['msg']}")
    return "; ".join(parts)


def tool_catalogue() -> list[dict]:
    return [
        {"name": name, "description": DESCRIPTIONS[name], "input_schema": _clean_schema(tool.args)}
        for name, tool in TOOLS.items()
    ]


def _clean_schema(model: type[BaseModel]) -> dict:
    """JSON schema for a tool's args, without Pydantic's auto-generated 'title' noise."""

    def strip_titles(node):
        if isinstance(node, dict):
            return {k: strip_titles(v) for k, v in node.items() if k != "title" or not isinstance(v, str)}
        if isinstance(node, list):
            return [strip_titles(v) for v in node]
        return node

    return strip_titles(model.model_json_schema(by_alias=True))


def create_app(store: Store | None = None, trace_path: Path | None = None) -> FastAPI:
    app = FastAPI(title="Alcovia assistant tools")
    app.state.store = store or Store.from_directory()
    trace = TraceLog(trace_path or default_trace_path())
    # One lock around every tool call and /reset: an action's checks, log write and memory update can
    # never interleave with another request.
    lock = threading.Lock()

    @app.exception_handler(RequestValidationError)
    async def on_bad_body(_: Request, error: RequestValidationError) -> JSONResponse:
        detail = describe_validation_errors(error.errors(), drop_prefix="body")
        return fail("invalid_request", f"Malformed request body: {detail}")

    @app.exception_handler(StarletteHTTPException)
    async def on_http_error(_: Request, error: StarletteHTTPException) -> JSONResponse:
        code: ErrorCode = "not_found" if error.status_code == 404 else "invalid_request"
        return fail(code, str(error.detail), status_code=error.status_code)

    @app.get("/", include_in_schema=False)
    def explorer() -> FileResponse:
        """A static page for trying the tools by hand. It only calls the endpoints below."""
        return FileResponse(EXPLORER_PAGE)

    @app.get("/tools")
    def list_tools() -> dict:
        return {"tools": tool_catalogue()}

    @app.post("/reset")
    def reset() -> JSONResponse:
        with lock:
            app.state.store = app.state.store.reset()
        return ok({"message": "Original data restored and action log cleared."})

    @app.post("/tools/{name}")
    def call_tool(name: str, body: ToolRequest) -> JSONResponse:
        started = time.perf_counter()
        record = {
            "request_id": uuid.uuid4().hex[:12],
            "tool": name if name in TOOLS else "unknown",
            "role": body.role if body.role in ROLES else "invalid",
            "student_id": None,
            "session_id": None,
        }
        try:
            with lock:
                data = _run_tool(app.state.store, name, body, record)
            response = ok(data)
            record.update(ok=True, error=None)
        except ToolError as error:
            response = fail(error.code, error.message, status_code=404 if name not in TOOLS else 200)
            record.update(ok=False, error=error.code)
        record["latency_ms"] = round((time.perf_counter() - started) * 1000, 2)
        trace.write(record)
        response.headers["X-Request-ID"] = record["request_id"]
        return response

    return app


def _run_tool(store: Store, name: str, body: ToolRequest, record: dict) -> dict:
    tool = TOOLS.get(name)
    if tool is None:
        raise ToolError("not_found", f"Unknown tool {name!r}. GET /tools lists the available tools.")
    caller = resolve_caller(store, body.caller_id, body.role)
    try:
        args = tool.args.model_validate(body.args)
    except ValidationError as error:
        raise ToolError("invalid_request", f"Invalid args: {describe_validation_errors(error.errors())}") from None
    # Only validated, normalised ids go into the trace.
    record["student_id"] = getattr(args, "student_id", None)
    record["session_id"] = getattr(args, "session_id", None)
    return tool.run(store, caller, args)


app = create_app()
