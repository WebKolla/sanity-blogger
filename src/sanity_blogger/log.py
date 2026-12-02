"""Structured JSON logging for CloudWatch Logs Insights."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from typing import Any


class Logger:
    def __init__(self, workflow_id: str | None = None, component: str = "sanity-blogger"):
        self.workflow_id = workflow_id
        self.component = component

    def bind(self, component: str) -> Logger:
        return Logger(self.workflow_id, component)

    def _emit(self, level: str, message: str, **data: Any) -> None:
        entry = {
            "ts": datetime.now(UTC).isoformat(),
            "level": level,
            "component": self.component,
            "message": message,
        }
        if self.workflow_id:
            entry["workflow_id"] = self.workflow_id
        if data:
            entry["data"] = data
        print(json.dumps(entry, default=str), file=sys.stdout, flush=True)

    def info(self, message: str, **data: Any) -> None:
        self._emit("INFO", message, **data)

    def warning(self, message: str, **data: Any) -> None:
        self._emit("WARNING", message, **data)

    def error(self, message: str, **data: Any) -> None:
        self._emit("ERROR", message, **data)
