"""Markdown -> Sanity Portable Text, plus small text utilities.

The writer agent produces Markdown (roughly 3-4x fewer output tokens than
hand-written Portable Text JSON, and it can't come back truncated or
malformed). This module converts it deterministically into Portable Text
blocks, including headings, lists, blockquotes, bold/italic/code and links.
"""

from __future__ import annotations

import html
import re
import unicodedata
import uuid
from collections.abc import Iterable

HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
BULLET_RE = re.compile(r"^(\s*)[-*+]\s+(.*)$")
NUMBER_RE = re.compile(r"^(\s*)\d+[.)]\s+(.*)$")
QUOTE_RE = re.compile(r"^>\s?(.*)$")
HR_RE = re.compile(r"^(\*\s*){3,}$|^(-\s*){3,}$|^(_\s*){3,}$")

# Inline tokens: link, bold+italic, bold, italic, code. Order matters.
# Emphasis markers must hug non-space text, so "5 * 3 * 2" stays plain text.
INLINE_RE = re.compile(
    r"\[(?P<link_text>[^\]]+)\]\((?P<link_url>(?:[^()\s]|\([^()\s]*\))+)(?:\s+\"[^\"]*\")?\)"
    r"|\*\*\*(?P<bold_em>\S(?:.*?\S)?)\*\*\*"
    r"|\*\*(?P<bold>\S(?:.*?\S)?)\*\*"
    r"|__(?P<bold2>\S(?:.*?\S)?)__"
    r"|(?<![\w*])\*(?P<em>[^*\s](?:[^*\n]*?[^*\s])?)\*(?![\w*])"
    r"|(?<![\w_])_(?P<em2>[^_\s](?:[^_\n]*?[^_\s])?)_(?![\w_])"
    r"|`(?P<code>[^`]+)`"
)

SAFE_HREF_RE = re.compile(r"^(https?://|/|#|mailto:)", re.IGNORECASE)

STYLE_FOR_LEVEL = {1: "h2", 2: "h2", 3: "h3", 4: "h4", 5: "h5", 6: "h6"}


def new_key() -> str:
    return uuid.uuid4().hex[:12]


def slugify(text: str, max_length: int = 96) -> str:
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    text = re.sub(r"[^\w\s-]", "", text.lower())
    text = re.sub(r"[-\s_]+", "-", text).strip("-")
    return text[:max_length].rstrip("-")


def _span(text: str, marks: list[str] | None = None) -> dict:
    return {"_type": "span", "_key": new_key(), "text": text, "marks": marks or []}


def parse_inline(text: str, base_marks: Iterable[str] = ()) -> tuple[list[dict], list[dict]]:
    """Return (children, markDefs) for one line of inline Markdown."""
    children: list[dict] = []
    mark_defs: list[dict] = []
    base = list(base_marks)
    pos = 0
    for m in INLINE_RE.finditer(text):
        if m.start() > pos:
            children.append(_span(text[pos : m.start()], base))
        if m.group("link_text") is not None:
            marks = base
            if SAFE_HREF_RE.match(m.group("link_url")):  # drop javascript:, data:, etc.
                key = new_key()
                mark_defs.append({"_type": "link", "_key": key, "href": m.group("link_url")})
                marks = base + [key]
            inner, inner_defs = parse_inline(m.group("link_text"), marks)
            children.extend(inner)
            mark_defs.extend(inner_defs)
        elif m.group("bold_em") is not None:
            inner, inner_defs = parse_inline(m.group("bold_em"), base + ["strong", "em"])
            children.extend(inner)
            mark_defs.extend(inner_defs)
        elif m.group("bold") is not None or m.group("bold2") is not None:
            inner, inner_defs = parse_inline(m.group("bold") or m.group("bold2"), base + ["strong"])
            children.extend(inner)
            mark_defs.extend(inner_defs)
        elif m.group("em") is not None or m.group("em2") is not None:
            inner, inner_defs = parse_inline(m.group("em") or m.group("em2"), base + ["em"])
            children.extend(inner)
            mark_defs.extend(inner_defs)
        elif m.group("code") is not None:
            children.append(_span(m.group("code"), base + ["code"]))
        pos = m.end()
    if pos < len(text):
        children.append(_span(text[pos:], base))
    if not children:
        children.append(_span("", base))
    return children, mark_defs


def _block(text: str, style: str = "normal", list_item: str | None = None, level: int | None = None) -> dict:
    children, mark_defs = parse_inline(text)
    block = {"_type": "block", "_key": new_key(), "style": style, "children": children, "markDefs": mark_defs}
    if list_item:
        block["listItem"] = list_item
        block["level"] = level or 1
    return block


def markdown_to_portable_text(markdown: str, drop_title: str | None = None) -> list[dict]:
    """Convert Markdown to a list of Portable Text blocks.

    ``drop_title``: if the document starts with an H1 equal to this title it is
    removed (the title lives in its own field).
    """
    blocks: list[dict] = []
    paragraph: list[str] = []
    list_indents: list[int] = []

    def flush_paragraph() -> None:
        if paragraph:
            blocks.append(_block(" ".join(s.strip() for s in paragraph)))
            paragraph.clear()

    lines = markdown.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    first_content = True
    for raw in lines:
        line = raw.rstrip()
        stripped = line.strip()
        if not stripped:
            flush_paragraph()
            continue
        if stripped.startswith("```"):
            flush_paragraph()
            continue  # code fences are not expected in blog prose; drop the fence markers
        if HR_RE.match(stripped):
            flush_paragraph()
            continue

        heading = HEADING_RE.match(stripped)
        if heading:
            flush_paragraph()
            level, text = len(heading.group(1)), heading.group(2)
            if first_content and level == 1 and drop_title and _norm(text) == _norm(drop_title):
                first_content = False
                continue
            blocks.append(_block(text, STYLE_FOR_LEVEL[level]))
            first_content = False
            continue

        bullet = BULLET_RE.match(line)
        number = NUMBER_RE.match(line) if not bullet else None
        if bullet or number:
            flush_paragraph()
            m = bullet or number
            indent = len(m.group(1).replace("\t", "    "))
            # Nesting depth comes from the stack of distinct indents, whatever their width.
            while list_indents and list_indents[-1] > indent:
                list_indents.pop()
            if not list_indents or list_indents[-1] < indent:
                list_indents.append(indent)
            blocks.append(_block(m.group(2), list_item="bullet" if bullet else "number", level=len(list_indents)))
            first_content = False
            continue
        list_indents.clear()

        quote = QUOTE_RE.match(stripped)
        if quote:
            flush_paragraph()
            if quote.group(1).strip():
                blocks.append(_block(quote.group(1), "blockquote"))
            first_content = False
            continue

        paragraph.append(stripped)
        first_content = False

    flush_paragraph()
    return blocks


def _norm(text: str) -> str:
    return re.sub(r"\W+", " ", text.lower()).strip()


def interleave_images(blocks: list[dict], images: list[dict], every_n_sections: int = 2) -> list[dict]:
    """Insert image blocks before every Nth H2 (after the first), evenly spread."""
    if not images:
        return list(blocks)
    h2_positions = [i for i, b in enumerate(blocks) if b.get("_type") == "block" and b.get("style") == "h2"]
    slots = h2_positions[1:][:: max(1, every_n_sections)]
    if not slots:
        # No headings: spread through the body instead.
        step = max(1, len(blocks) // (len(images) + 1))
        slots = list(range(step, len(blocks), step))
    out = list(blocks)
    for offset, (slot, image) in enumerate(zip(slots, images, strict=False)):
        out.insert(slot + offset, image)
    return out


def blocks_to_text(blocks: Iterable[dict]) -> str:
    parts = []
    for block in blocks:
        if block.get("_type") == "block":
            parts.append("".join(c.get("text", "") for c in block.get("children", [])))
    return "\n".join(p for p in parts if p)


def markdown_to_text(markdown: str) -> str:
    return blocks_to_text(markdown_to_portable_text(markdown))


def markdown_links(markdown: str) -> list[str]:
    return [m.group("link_url") for m in INLINE_RE.finditer(markdown) if m.group("link_text") is not None]


def blocks_to_html(blocks: Iterable[dict], image_urls: dict[str, str] | None = None) -> str:
    """Minimal, safe HTML rendering for review pages and emails."""
    out: list[str] = []
    open_list: str | None = None
    for block in blocks:
        if block.get("_type") == "image":
            if open_list:
                out.append(f"</{open_list}>")
                open_list = None
            src = (image_urls or {}).get(block.get("_key", ""), block.get("url", ""))
            if src:
                alt = html.escape(block.get("alt", ""))
                out.append(f'<p><img src="{html.escape(src)}" alt="{alt}" style="max-width:100%;border-radius:8px"></p>')
            continue
        if block.get("_type") != "block":
            continue
        defs = {d["_key"]: d for d in block.get("markDefs", [])}
        inner = "".join(_span_html(c, defs) for c in block.get("children", []))
        list_item = block.get("listItem")
        if list_item:
            tag = "ul" if list_item == "bullet" else "ol"
            if open_list != tag:
                if open_list:
                    out.append(f"</{open_list}>")
                out.append(f"<{tag}>")
                open_list = tag
            out.append(f"<li>{inner}</li>")
            continue
        if open_list:
            out.append(f"</{open_list}>")
            open_list = None
        style = block.get("style", "normal")
        tag = {"normal": "p", "blockquote": "blockquote"}.get(style, style if style.startswith("h") else "p")
        out.append(f"<{tag}>{inner}</{tag}>")
    if open_list:
        out.append(f"</{open_list}>")
    return "\n".join(out)


def _span_html(span: dict, defs: dict) -> str:
    text = html.escape(span.get("text", ""))
    for mark in reversed(span.get("marks", [])):
        if mark == "strong":
            text = f"<strong>{text}</strong>"
        elif mark == "em":
            text = f"<em>{text}</em>"
        elif mark == "code":
            text = f"<code>{text}</code>"
        elif mark in defs and defs[mark].get("_type") == "link":
            href = defs[mark].get("href", "")
            if SAFE_HREF_RE.match(href):
                text = f'<a href="{html.escape(href)}">{text}</a>'
    return text
