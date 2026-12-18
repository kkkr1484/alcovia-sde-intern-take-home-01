"""logs/trace.jsonl: one line per tool call, for debugging. Metadata only: never names, free text
(feedback, summaries, queries) or contact details."""

import json
import os
import threading
from pathlib import Path

from app.action_log import PROJECT_ROOT


def default_trace_path() -> Path:
    return Path(os.environ.get("ALCOVIA_TRACE_LOG") or PROJECT_ROOT / "logs" / "trace.jsonl")


class TraceLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._lock = threading.Lock()

    def write(self, record: dict) -> None:
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(record) + "\n")
