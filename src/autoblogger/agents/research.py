"""Research: turn a topic into a brief the writer (and checker) can work from."""

from __future__ import annotations

from ..llm import STRING, STRING_LIST, object_schema
from .base import Context, site_brief

RESEARCH_SCHEMA = object_schema(
    {
        "search_intent": STRING,
        "primary_keyword": STRING,
        "secondary_keywords": STRING_LIST,
        "key_facts": STRING_LIST,
        "practical_points": STRING_LIST,
        "unique_angle": STRING,
        "outline": STRING_LIST,
        "must_include": STRING_LIST,
        "faq": STRING_LIST,
    }
)


class ResearchAgent:
    name = "research"

    def __init__(self, ctx: Context):
        self.ctx = ctx

    def run(self, topic: dict) -> dict:
        content = self.ctx.site["content"]
        prompt = f"""{site_brief(self.ctx.site)}

Prepare a research brief for a blog article.

Topic: {topic["title"]}
Category: {topic["category"]}
Seed keywords: {", ".join(topic["keywords"])}
{f"Suggested angle: {topic['angle']}" if topic.get("angle") else ""}

Return:
- search_intent: what someone searching for this wants to get done, in one or two sentences.
- primary_keyword: the single phrase the article should rank for (usually the first seed keyword).
- secondary_keywords: 3-6 related phrases.
- key_facts: 5-8 concrete, verifiable facts the article should state. Only include facts you are
  confident are accurate and current; leave a fact out rather than guess. No invented statistics.
- practical_points: 4-8 actionable tips or how-to details.
- unique_angle: what will make this article more useful than what already ranks.
- outline: 6-10 H2 section headings in order.
- must_include: 3-6 short items the article must cover (2-5 words each).
- faq: 3-5 questions readers commonly ask.
{f"Site-wide items every article should cover: {', '.join(content['must_include'])}" if content.get("must_include") else ""}"""

        brief = self.ctx.llm.structured(
            agent=self.name,
            system="You are a meticulous research editor. Accuracy matters more than volume.",
            prompt=prompt,
            schema=RESEARCH_SCHEMA,
            max_tokens=8000,
            effort="medium",
        )
        # Site-wide must-include items are always checked, whatever the model returned.
        for item in content.get("must_include") or []:
            if item not in brief["must_include"]:
                brief["must_include"].append(item)
        brief["primary_keyword"] = brief.get("primary_keyword") or topic["keywords"][0]
        return brief
