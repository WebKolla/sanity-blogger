from conftest import ARTICLE_MD, BRIEF, article_payload
from sanity_blogger.agents.checker import ContentChecker, count_syllables, flesch_reading_ease
from sanity_blogger.agents.writer import word_count

IMAGES = [{"url": f"https://img/{i}.jpg"} for i in range(3)]


def article(md=ARTICLE_MD):
    a = article_payload(md)
    a["word_count"] = word_count(md)
    return a


def test_good_article_is_approved(site):
    result = ContentChecker(site).check(article(), BRIEF, IMAGES, recent=[])
    assert result["status"] == "APPROVED", result["revisions"]
    assert result["quality_score"] >= 0.85
    assert result["checks"]["seo"]["internal_links"] == 3


def test_duplicate_of_published_article_is_rejected(site):
    recent = [{"article_title": "Pour over coffee guide", "article": {"body_markdown": ARTICLE_MD}}]
    result = ContentChecker(site).check(article(), BRIEF, IMAGES, recent=recent)
    assert result["status"] == "REJECTED"
    assert "uniqueness" in result["critical_failures"]


def test_missing_must_include_items_produce_fixes(site):
    brief = {**BRIEF, "must_include": ["altitude and roast density", "water hardness minerals", "grind size"]}
    result = ContentChecker(site).check(article(), brief, IMAGES, recent=[])
    assert result["status"] != "APPROVED"
    assert any("water hardness" in r for r in result["revisions"])


def test_short_meta_and_no_images_lower_seo(site):
    a = article()
    a["meta_description"] = "Too short."
    result = ContentChecker(site).check(a, BRIEF, [], recent=[])
    seo = result["checks"]["seo"]
    assert seo["subchecks"]["meta_description_length"] is False
    assert seo["subchecks"]["images"] is False
    assert any("meta_description" in fix for fix in seo["fixes"])


def test_readability_helpers():
    assert count_syllables("coffee") == 2
    assert count_syllables("the") == 1
    easy = flesch_reading_ease("The cat sat. The dog ran. We had fun.")
    hard = flesch_reading_ease(
        "Notwithstanding considerable organisational heterogeneity, institutional implementation necessitates comprehensive multidimensional evaluation."
    )
    assert easy > 80 > hard


def test_non_ascii_keywords(site):
    from sanity_blogger.agents.checker import phrase_count

    assert phrase_count("café crème", "Un café crème, s'il vous plaît. CAFÉ CRÈME!") == 2
    assert phrase_count("node.js", "We use Node.js daily") == 1


def test_missing_must_include_is_never_approved_even_with_high_score(site):
    site["quality"]["approve_threshold"] = 0.5
    brief = {**BRIEF, "must_include": ["water hardness minerals", "storage containers", "grind size"]}
    result = ContentChecker(site).check(article(), brief, IMAGES, recent=[])
    assert result["quality_score"] >= 0.5
    assert result["critical_failures"] == ["research_alignment"] and result["status"] == "NEEDS_REVISION"


def test_low_score_is_rejected(site):
    a = article("## Tiny\n\nNothing useful here.")
    a["meta_title"] = a["meta_description"] = "x"
    result = ContentChecker(site).check(a, BRIEF, [], recent=[])
    assert result["status"] == "REJECTED" and result["quality_score"] < 0.7


def test_internal_link_check_skipped_without_configured_links(site):
    site["internal_links"] = []
    result = ContentChecker(site).check(article(), BRIEF, IMAGES, recent=[])
    assert "internal_links" not in result["checks"]["seo"]["subchecks"]


def test_overused_words_flagged(site):
    md = "## Coffee\n\n" + " ".join(["Extraction matters for flavour."] * 40)
    result = ContentChecker(site).check(article(md), BRIEF, IMAGES, recent=[])
    assert "extraction" in result["checks"]["readability"]["overused_words"]
