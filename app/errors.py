"""The only errors a tool may return. Every refusal in the service raises ToolError."""

from typing import Literal

ErrorCode = Literal["forbidden", "not_found", "invalid_request", "needs_clarification"]


class ToolError(Exception):
    def __init__(self, code: ErrorCode, message: str) -> None:
        super().__init__(message)
        self.code: ErrorCode = code
        self.message = message
