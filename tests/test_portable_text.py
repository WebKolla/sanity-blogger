from autoblogger.portable_text import (
    blocks_to_html,
    interleave_images,
    markdown_links,
    markdown_to_portable_text,
    markdown_to_text,
    slugify,
)


def test_headings_lists_and_paragraphs():
    md = "# Title\n\nIntro line one\nline two.\n\n## Section\n\n- one\n- two\n  - nested\n\n1. first\n2. second\n\n> quoted"
    blocks = markdown_to_portable_text(md, drop_title="Title")
    styles = [(b["style"], b.get("listItem"), b.get("level")) for b in blocks]
    assert styles == [
        ("normal", None, None),
        ("h2", None, None),
        ("normal", "bullet", 1),
        ("normal", "bullet", 1),
        ("normal", "bullet", 2),
        ("normal", "number", 1),
        ("normal", "number", 1),
        ("blockquote", None, None),
    ]
    assert blocks[0]["children"][0]["text"] == "Intro line one line two."


def test_title_not_dropped_when_different():
    blocks = markdown_to_portable_text("# Something else\n\nBody", drop_title="Title")
    assert blocks[0]["style"] == "h2"


def test_inline_marks_and_links():
    (block,) = markdown_to_portable_text("Use **bold**, *italic*, `code` and [a link](https://x.io/a).")
    spans = block["children"]
    assert [s["text"] for s in spans] == ["Use ", "bold", ", ", "italic", ", ", "code", " and ", "a link", "."]
    assert spans[1]["marks"] == ["strong"]
    assert spans[3]["marks"] == ["em"]
    assert spans[5]["marks"] == ["code"]
    (link_def,) = block["markDefs"]
    assert link_def == {"_type": "link", "_key": spans[7]["marks"][0], "href": "https://x.io/a"}


def test_bold_link_nested():
    (block,) = markdown_to_portable_text("**[bold link](https://x.io)**")
    span = block["children"][0]
    assert "strong" in span["marks"] and len(span["marks"]) == 2


def test_snake_case_words_are_not_italicised():
    (block,) = markdown_to_portable_text("my_variable_name stays plain")
    assert all(not s["marks"] for s in block["children"])


def test_keys_are_unique():
    blocks = markdown_to_portable_text("\n\n".join(f"para {i} with [link](https://e.com/{i})" for i in range(50)))
    keys = [b["_key"] for b in blocks] + [c["_key"] for b in blocks for c in b["children"]]
    assert len(keys) == len(set(keys))


def test_interleave_images_before_h2s():
    md = "\n\n".join(f"## H{i}\n\npara {i}" for i in range(6))
    blocks = markdown_to_portable_text(md)
    images = [{"_type": "image", "_key": f"img{i}"} for i in range(2)]
    out = interleave_images(blocks, images, every_n_sections=2)
    idx = [i for i, b in enumerate(out) if b["_type"] == "image"]
    assert len(idx) == 2
    assert all(out[i + 1]["style"] == "h2" for i in idx)


def test_text_links_slug_and_html_escaping():
    md = "Hello [site](https://e.com) and [rel](/about). <script>"
    assert markdown_links(md) == ["https://e.com", "/about"]
    assert "Hello site and rel." in markdown_to_text(md)
    html = blocks_to_html(markdown_to_portable_text(md))
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert slugify("Café: The Best   Beans!") == "cafe-the-best-beans"


def test_javascript_links_are_not_rendered():
    html = blocks_to_html(markdown_to_portable_text("[x](javascript:alert(1))"))
    assert "href" not in html


def test_four_space_nesting_is_level_two():
    blocks = markdown_to_portable_text("- a\n    - b\n        - c\n    - d\n- e")
    assert [b["level"] for b in blocks] == [1, 2, 3, 2, 1]


def test_url_with_parentheses():
    (block,) = markdown_to_portable_text("See [wiki](https://en.wikipedia.org/wiki/Foo_(bar)) now")
    assert block["markDefs"][0]["href"] == "https://en.wikipedia.org/wiki/Foo_(bar)"
    assert "".join(c["text"] for c in block["children"]) == "See wiki now"


def test_bold_italic_and_arithmetic():
    (block,) = markdown_to_portable_text("***both*** and 5 * 3 * 2")
    assert block["children"][0]["text"] == "both" and set(block["children"][0]["marks"]) == {"strong", "em"}
    assert block["children"][1]["text"] == " and 5 * 3 * 2" and block["children"][1]["marks"] == []


def test_unsafe_link_scheme_is_not_stored():
    (block,) = markdown_to_portable_text("[click](javascript:alert(1)) [ok](/x)")
    assert [d["href"] for d in block["markDefs"]] == ["/x"]
