"""Topic discovery: pick the next topic that hasn't been published yet.

Order of preference:
1. A topic passed explicitly in the trigger event.
2. An unpublished topic from site.json, favouring the least-covered category.
3. A fresh topic proposed by Claude (when the bank is empty or exhausted and
   ``generate_topics_when_exhausted`` is true).
"""

from __future__ import annotations

import random
import re
from collections import Counter

from ..llm import STRING, STRING_LIST, object_schema
from .base import Context, site_brief

TOPIC_SCHEMA = object_schema(
    {
        "title": STRING,
        "category": STRING,
        "keywords": STRING_LIST,
        "angle": STRING,
    }
)


def _norm(text: str) -> str:
    return re.sub(r"\W+", " ", (text or "").lower()).strip()


class TopicDiscoveryAgent:
    name = "topic_discovery"

    def __init__(self, ctx: Context):
        self.ctx = ctx

    def run(self, override: dict | str | None = None) -> dict:
        if override:
            topic = {"title": override} if isinstance(override, str) else dict(override)
            match = next((t for t in self.ctx.site["topics"] if _norm(t["title"]) == _norm(topic["title"])), None)
            topic = {**(match or {}), **topic}
            return self._normalise(topic, reason="requested in trigger event")

        # Published articles plus ones still waiting for review count as "taken".
        published = [
            item
            for status in ("published", "awaiting_approval", "drafted")
            for item in self.ctx.store.recent(status, limit=None)
        ]
        published_titles = {_norm((p.get("topic") or {}).get("title", "")) for p in published}
        published_titles |= {_norm(p.get("article_title", "")) for p in published}
        category_counts = Counter((p.get("topic") or {}).get("category", "") for p in published)

        available = [t for t in self.ctx.site["topics"] if _norm(t["title"]) not in published_titles]
        if available:
            least = min(category_counts.get(t.get("category", ""), 0) for t in available)
            pool = [t for t in available if category_counts.get(t.get("category", ""), 0) == least]
            return self._normalise(random.choice(pool), reason="next unpublished topic from site.json")

        if not self.ctx.site["generate_topics_when_exhausted"]:
            raise RuntimeError("Every topic in site.json has been published; add more topics.")
        return self._generate(published)

    def _generate(self, published: list[dict]) -> dict:
        categories = sorted({t.get("category") for t in self.ctx.site["topics"] if t.get("category")})
        recent_titles = [p.get("article_title") or (p.get("topic") or {}).get("title") for p in published[:60]]
        prompt = f"""{site_brief(self.ctx.site)}

Propose ONE new blog article topic for this site.

Already published (do not repeat or closely paraphrase any of these):
{chr(10).join(f"- {t}" for t in recent_titles if t) or "- (nothing yet)"}

Existing categories (reuse one if it fits, otherwise create a short new one): {", ".join(categories) or "(none yet)"}

Pick a topic with clear search intent that the site's audience actually looks for, and that the site
can credibly write about. Return 3-6 search keywords, most important first."""
        topic = self.ctx.llm.structured(
            agent=self.name,
            system="You are an SEO content strategist planning a blog's editorial calendar.",
            prompt=prompt,
            schema=TOPIC_SCHEMA,
            max_tokens=4000,
            effort="low",
        )
        return self._normalise(topic, reason="generated (topic bank exhausted)")

    def _normalise(self, topic: dict, reason: str) -> dict:
        keywords = [k for k in topic.get("keywords") or [] if k] or [topic["title"].lower()]
        result = {
            "title": topic["title"],
            "category": topic.get("category") or "General",
            "keywords": keywords,
            "angle": topic.get("angle", ""),
            "selection_reason": reason,
        }
        self.ctx.log.info("Topic selected", **result)
        return result
