"""HTML rendering for the approval email and the review page."""

from __future__ import annotations

import html
from typing import Any

from .portable_text import blocks_to_html, markdown_to_portable_text

CSS = """
body{font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Arial,sans-serif;max-width:760px;margin:0 auto;padding:24px;color:#1a202c;line-height:1.6}
.badge{display:inline-block;padding:6px 14px;border-radius:999px;color:#fff;font-weight:600}
.card{background:#f7fafc;border-left:4px solid #4a5568;padding:12px 16px;margin:16px 0;border-radius:4px}
.btn{display:inline-block;padding:12px 24px;margin:6px;border-radius:6px;font-weight:600;text-decoration:none;border:0;cursor:pointer;font-size:16px}
.approve{background:#2f855a;color:#fff}.decline{background:#c53030;color:#fff}.review{background:#2b6cb0;color:#fff}
.muted{color:#718096;font-size:13px}article{border-top:1px solid #e2e8f0;margin-top:24px;padding-top:8px}
"""


def score_colour(status: str) -> str:
    return {"APPROVED": "#2f855a", "NEEDS_REVISION": "#c05621"}.get(status, "#c53030")


def quality_report(validation: dict) -> str:
    e = html.escape
    status = validation.get("status", "UNKNOWN")
    score = round(float(validation.get("quality_score", 0)) * 100)
    rows = "".join(
        f"<li>{e(c.get('label', name))}: <strong>{round(float(c.get('score', 0)) * 100)}%</strong>"
        f"{'' if c.get('passed') else ' ⚠️'}</li>"
        for name, c in (validation.get("checks") or {}).items()
    )
    todo = "".join(f"<li>{e(r)}</li>" for r in (validation.get("revisions") or [])[:8])
    return f"""
<p><span class="badge" style="background:{score_colour(status)}">Quality {score}/100 · {e(status)}</span></p>
<div class="card"><strong>Checks</strong><ul>{rows}</ul>
{f"<strong>Remaining suggestions</strong><ul>{todo}</ul>" if todo else ""}</div>"""


def article_meta(article: dict, topic: dict) -> str:
    e = html.escape
    return f"""<div class="card">
<div><strong>Meta title:</strong> {e(article.get('meta_title', ''))}</div>
<div><strong>Meta description:</strong> {e(article.get('meta_description', ''))}</div>
<div><strong>Slug:</strong> {e(article.get('slug', ''))} · <strong>Category:</strong> {e(topic.get('category', ''))}
 · <strong>Words:</strong> {article.get('word_count', '?')} · <strong>Read:</strong> {article.get('reading_time_minutes', '?')} min</div>
</div>"""


def render_article(article: dict, images: list[dict], max_blocks: int | None = None) -> str:
    blocks = markdown_to_portable_text(article["body_markdown"], drop_title=article["title"])
    if max_blocks:
        blocks = blocks[:max_blocks]
    gallery = "".join(
        f'<img src="{html.escape(i["url"])}" alt="{html.escape(i.get("alt", ""))}" '
        f'style="width:30%;margin:1%;border-radius:6px">'
        for i in images[:6]
    )
    return f"<h1>{html.escape(article['title'])}</h1><div>{gallery}</div>{blocks_to_html(blocks)}"


def approval_email(site_name: str, workflow: dict, review_url: str) -> tuple[str, str]:
    article, topic, validation = workflow["article"], workflow["topic"], workflow["validation"]
    score = round(float(validation.get("quality_score", 0)) * 100)
    subject = f"[{site_name}] Review: {article['title'][:80]} ({score}/100)"
    body = f"""<html><head><style>{CSS}</style></head><body>
<h2>New article ready for review</h2>
{quality_report(validation)}
<p><a class="btn review" href="{html.escape(review_url)}">Review &amp; publish</a></p>
{article_meta(article, topic)}
<article>{render_article(article, workflow.get("images", []), max_blocks=12)}
<p class="muted">… preview truncated. Open the review page to read the full article.</p></article>
<p class="muted">Workflow {html.escape(workflow["workflow_id"])}. The review link expires; nothing is published until you confirm on the review page.</p>
</body></html>"""
    return subject, body


def review_page(workflow: dict, token: str, actionable: bool, message: str | None = None) -> str:
    e = html.escape
    article, topic = workflow["article"], workflow["topic"]
    buttons = (
        f"""<form method="post" style="margin:16px 0">
<input type="hidden" name="id" value="{e(workflow['workflow_id'])}">
<input type="hidden" name="token" value="{e(token)}">
<button class="btn approve" name="action" value="approve">Approve &amp; publish</button>
<button class="btn decline" name="action" value="decline">Decline</button>
</form>"""
        if actionable
        else f"<p class='card'>This article is <strong>{e(workflow.get('status', ''))}</strong>.</p>"
    )
    return f"""<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex"><title>Review: {e(article['title'])}</title><style>{CSS}</style></head><body>
{f"<p class='card'>{e(message)}</p>" if message else ""}
{quality_report(workflow.get("validation") or {})}
{buttons}
{article_meta(article, topic)}
<article>{render_article(article, workflow.get("images", []))}</article>
{buttons}
</body></html>"""


def simple_page(title: str, message: str, link: str | None = None, status: int = 200) -> dict[str, Any]:
    e = html.escape
    link_html = f'<p><a href="{e(link)}">{e(link)}</a></p>' if link else ""
    return {
        "statusCode": status,
        "headers": {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store"},
        "body": f"<!doctype html><html><head><meta charset='utf-8'><title>{e(title)}</title><style>{CSS}</style></head>"
        f"<body><h1>{e(title)}</h1><p>{e(message)}</p>{link_html}</body></html>",
    }
