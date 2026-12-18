"""HTTP layer: routes, the response envelope, and turning every error into one of the four codes.

HTTP status: every tool outcome (ok or refused, including a malformed body) is 200 with the envelope;
an unknown tool name is 404 not_found; other unknown routes keep their HTTP status but use the envelope too.
"""

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.errors import ErrorCode, ToolError
from app.policy import resolve_caller
from app.schemas import DESCRIPTIONS, ToolRequest
from app.store import Store
from app.tools import TOOLS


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


def create_app(store: Store | None = None) -> FastAPI:
    app = FastAPI(title="Alcovia assistant tools")
    app.state.store = store or Store.from_directory()

    @app.exception_handler(ToolError)
    async def on_tool_error(_: Request, error: ToolError) -> JSONResponse:
        return fail(error.code, error.message)

    @app.exception_handler(RequestValidationError)
    async def on_bad_body(_: Request, error: RequestValidationError) -> JSONResponse:
        detail = describe_validation_errors(error.errors(), drop_prefix="body")
        return fail("invalid_request", f"Malformed request body: {detail}")

    @app.exception_handler(StarletteHTTPException)
    async def on_http_error(_: Request, error: StarletteHTTPException) -> JSONResponse:
        code: ErrorCode = "not_found" if error.status_code == 404 else "invalid_request"
        return fail(code, str(error.detail), status_code=error.status_code)

    @app.get("/tools")
    def list_tools() -> dict:
        return {"tools": tool_catalogue()}

    @app.post("/tools/{name}")
    def call_tool(name: str, body: ToolRequest) -> JSONResponse:
        tool = TOOLS.get(name)
        if tool is None:
            return fail("not_found", f"Unknown tool {name!r}. GET /tools lists the available tools.", 404)

        caller = resolve_caller(app.state.store, body.caller_id, body.role)
        try:
            args = tool.args.model_validate(body.args)
        except ValidationError as error:
            raise ToolError("invalid_request", f"Invalid args: {describe_validation_errors(error.errors())}") from None
        return ok(tool.run(app.state.store, caller, args))

    return app


app = create_app()
