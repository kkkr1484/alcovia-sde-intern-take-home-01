"""actions_log.jsonl: one JSON line per successful action. It is the record of every change, and is read
back at startup, so reschedules, generated ids and monthly counts survive a restart.

Line shape: {"action_id", "action", "at", "caller_id", "role", "args", "result"}.
"""

import json
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def default_log_path() -> Path:
    """Repo root, unless ALCOVIA_ACTIONS_LOG points elsewhere (tests use a temporary folder)."""
    return Path(os.environ.get("ALCOVIA_ACTIONS_LOG") or PROJECT_ROOT / "actions_log.jsonl")


class ActionLog:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.entries: list[dict] = self._read()

    def _read(self) -> list[dict]:
        if not self.path.exists():
            return []
        entries = []
        for number, line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), start=1):
            if not line.strip():
                continue
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError as error:
                # Refuse to start rather than silently forget an action that really happened.
                raise ValueError(f"{self.path} line {number} is not valid JSON") from error
        return entries

    def append(self, entry: dict) -> None:
        """Write to disk first (flushed and synced), then remember it in memory."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry, ensure_ascii=False) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        self.entries.append(entry)

    def clear(self) -> None:
        if self.path.exists():
            self.path.write_text("", encoding="utf-8")
        self.entries = []

    def next_id(self, action: str, prefix: str) -> str:
        """Sequential ids per action, e.g. T-0001. Unique because the log is append-only until /reset."""
        count = sum(1 for entry in self.entries if entry["action"] == action)
        return f"{prefix}-{count + 1:04d}"
