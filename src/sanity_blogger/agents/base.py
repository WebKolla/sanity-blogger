"""Shared context passed to every agent."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ..config import Settings
    from ..credentials import Credentials
    from ..llm import LLM
    from ..log import Logger
    from ..metrics import Metrics
    from ..store import WorkflowStore


@dataclass
class Context:
    workflow_id: str
    settings: Settings
    site: dict
    credentials: Credentials
    llm: LLM
    store: WorkflowStore
    metrics: Metrics
    log: Logger


def site_brief(site: dict) -> str:
    """A compact description of the site, reused across prompts."""
    s = site["site"]
    lines = [
        f"Site: {s['name']} ({s['url']})",
        f"What it is about: {s['description']}",
    ]
    if s.get("audience"):
        lines.append(f"Audience: {s['audience']}")
    if s.get("voice"):
        lines.append(f"Voice: {s['voice']}")
    if s.get("language"):
        lines.append(f"Language / locale: {s['language']}")
    return "\n".join(lines)
