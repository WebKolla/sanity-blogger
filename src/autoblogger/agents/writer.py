"""SEO writer: drafts the article in Markdown and revises it from checker feedback."""

from __future__ import annotations

import json
import re

from ..llm import STRING, STRING_LIST, object_schema
from ..portable_text import markdown_to_text, slugify
from .base import Context, site_brief

ARTICLE_SCHEMA = object_schema(
    {
        "title": STRING,
        "slug": STRING,
        "meta_title": STRING,
        "meta_description": STRING,
        "excerpt": STRING,
        "keywords": STRING_LIST,
        "image_search_terms": STRING_LIST,
        "body_markdown": STRING,
    }
)

SYSTEM = (
    "You are a senior editor who writes search-optimised blog articles that people actually want to read: "
    "specific, accurate, well structured, and free of filler. You write for humans first and search engines second."
)


def word_count(markdown: str) -> int:
    return len(re.findall(r"\b[\w'-]+\b", markdown_to_text(markdown)))


class WriterAgent:
    name = "writer"

    def __init__(self, ctx: Context):
        self.ctx = ctx

    def _requirements(self, brief: dict) -> str:
        site = self.ctx.site
        content = site["content"]
        q = site["quality"]
        wc = content["word_count"]
        links = site.get("internal_links") or []
        link_lines = "\n".join(f"- [{link['anchor']}]({link['url']})" for link in links) or "- (none configured)"
        return f"""REQUIREMENTS
- Length: {wc["min"]}-{wc["max"]} words of body text.
- Primary keyword: "{brief["primary_keyword"]}". Use it in the title, in the first paragraph, in at least one
  H2, and naturally through the text (roughly {q["keyword_density"]["min"]}-{q["keyword_density"]["max"]}% density). Never stuff keywords.
- Secondary keywords (use naturally): {", ".join(brief.get("secondary_keywords", []))}
- Cover every item in must_include and state the key facts from the brief accurately.
- Internal links: include {q["internal_links"]["min"]}-{q["internal_links"]["max"]} links from this list where they genuinely help the reader, as Markdown links with natural anchor text:
{link_lines}
- {site["site"].get("brand_guidance") or f"Mention {site['site']['name']} only where it is genuinely relevant; this is not an advert."}
- End with a short conclusion and a clear next step for the reader.
{content.get("extra_instructions", "")}

FORMAT
- body_markdown: Markdown only. Use ## for sections and ### for subsections; do not repeat the title as a # heading.
  Use short paragraphs, bullet or numbered lists where they help, and **bold** sparingly. No images, no HTML, no tables.
- title: compelling, includes the primary keyword, under 70 characters.
- meta_title: {q["meta_title"]["min"]}-{q["meta_title"]["max"]} characters, includes the primary keyword.
- meta_description: {q["meta_description"]["min"]}-{q["meta_description"]["max"]} characters, includes the primary keyword and a reason to click.
- excerpt: 1-2 sentence summary for listing pages.
- slug: short, lowercase, hyphenated, includes the primary keyword.
- keywords: 4-8 SEO keywords, primary first.
- image_search_terms: 3-5 short, concrete stock-photo search phrases that match the article's sections."""

    def write(self, topic: dict, brief: dict) -> dict:
        prompt = f"""{site_brief(self.ctx.site)}

Write a complete blog article.

TOPIC: {topic["title"]}
CATEGORY: {topic["category"]}

RESEARCH BRIEF (JSON):
{json.dumps(brief, indent=2, ensure_ascii=False)}

{self._requirements(brief)}"""
        return self._finish(self._call(prompt))

    def revise(self, article: dict, brief: dict, feedback: list[str]) -> dict:
        prompt = f"""{site_brief(self.ctx.site)}

An automated quality check flagged problems with this draft. Revise it to fix every item below while
keeping what already works. Return the full revised article, not a diff.

PROBLEMS TO FIX:
{chr(10).join(f"- {item}" for item in feedback)}

RESEARCH BRIEF (JSON):
{json.dumps(brief, indent=2, ensure_ascii=False)}

{self._requirements(brief)}

CURRENT DRAFT (JSON):
{json.dumps({k: article[k] for k in ARTICLE_SCHEMA["properties"]}, indent=2, ensure_ascii=False)}"""
        return self._finish(self._call(prompt))

    def _call(self, prompt: str) -> dict:
        return self.ctx.llm.structured(
            agent=self.name,
            system=SYSTEM,
            prompt=prompt,
            schema=ARTICLE_SCHEMA,
            max_tokens=32000,
            effort="high",
        )

    def _finish(self, article: dict) -> dict:
        article["slug"] = slugify(article.get("slug") or article["title"]) or slugify(article["title"])
        article["word_count"] = word_count(article["body_markdown"])
        article["reading_time_minutes"] = max(1, round(article["word_count"] / 225))
        self.ctx.log.info("Draft ready", title=article["title"], words=article["word_count"])
        return article
