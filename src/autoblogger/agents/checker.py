"""Content checker: deterministic QA gate (no LLM calls, no cost).

Five checks, each scored 0..1 with partial credit, combined with configurable
weights into a quality score:

* fact_coverage       - are the brief's key facts actually in the article?
* seo                 - keyword placement & density, meta lengths, links, images
* research_alignment  - are the must-include items covered?
* uniqueness          - 3-word shingle overlap with recently published articles
* readability         - Flesch reading ease, word count, repetition

Decision: APPROVED (score >= approve_threshold and no critical failure),
NEEDS_REVISION (>= reject_threshold), otherwise REJECTED. A uniqueness or
research-alignment failure is critical. Every failed sub-check produces a
concrete instruction that is fed back to the writer for revision.
"""

from __future__ import annotations

import re
from collections import Counter

from ..portable_text import markdown_links, markdown_to_text
from ..sanity import is_internal_link

STOPWORDS = set(
    """a about above after again against all am an and any are as at be because been before being below
    between both but by can could did do does doing down during each few for from further had has have having
    he her here hers him his how i if in into is it its itself just me more most my no nor not now of off on
    once only or other our ours out over own same she should so some such than that the their theirs them then
    there these they this those through to too under until up very was we were what when where which while who
    whom why will with you your yours also may might must one two three per via""".split()
)

# Unicode-aware: "café", "crème" and non-Latin scripts are words too.
WORD_RE = re.compile(r"[^\W_][\w'-]*")


def words(text: str) -> list[str]:
    return WORD_RE.findall(text.lower())


def content_words(text: str) -> set[str]:
    return {w for w in words(text) if w not in STOPWORDS and len(w) > 2}


def stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 3 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


def coverage(item: str, article_stems: set[str], threshold: float = 0.5) -> bool:
    terms = {stem(w) for w in content_words(item)}
    if not terms:
        return True
    return len(terms & article_stems) / len(terms) >= threshold


def count_syllables(word: str) -> int:
    word = word.lower().strip("'")
    if len(word) <= 3:
        return 1
    word = re.sub(r"(?:[^laeiouy]es|ed|[^laeiouy]e)$", "", word)
    word = re.sub(r"^y", "", word)
    return max(1, len(re.findall(r"[aeiouy]{1,2}", word)))


def flesch_reading_ease(text: str) -> float:
    sentences = [s for s in re.split(r"[.!?]+|\n", text) if words(s)]
    all_words = words(text)
    if not sentences or not all_words:
        return 0.0
    syllables = sum(count_syllables(w) for w in all_words)
    return 206.835 - 1.015 * (len(all_words) / len(sentences)) - 84.6 * (syllables / len(all_words))


def shingles(text: str, n: int = 3) -> set[tuple[str, ...]]:
    toks = [w for w in words(text) if w not in STOPWORDS]
    return {tuple(toks[i : i + n]) for i in range(max(0, len(toks) - n + 1))}


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def phrase_count(phrase: str, text: str) -> int:
    """Occurrences of ``phrase`` as a token sequence (case-insensitive, punctuation-agnostic)."""
    needle = words(phrase)
    if not needle:
        return 0
    hay = words(text)
    n = len(needle)
    return sum(1 for i in range(len(hay) - n + 1) if hay[i : i + n] == needle)


def in_range(value: float, rng: dict) -> bool:
    return rng["min"] <= value <= rng["max"]


class ContentChecker:
    name = "content_checker"

    def __init__(self, site: dict):
        self.site = site
        self.q = site["quality"]

    def check(self, article: dict, brief: dict, images: list[dict], recent: list[dict]) -> dict:
        text = markdown_to_text(article["body_markdown"])
        stems = {stem(w) for w in content_words(text)}
        checks = {
            "fact_coverage": self._fact_coverage(brief, stems),
            "seo": self._seo(article, brief, text, images),
            "research_alignment": self._alignment(brief, stems),
            "uniqueness": self._uniqueness(article, text, recent),
            "readability": self._readability(article, text),
        }
        weights = self.q["weights"]
        total_weight = sum(weights.values()) or 1
        score = round(sum(checks[k]["score"] * w for k, w in weights.items()) / total_weight, 3)

        critical = [k for k in ("uniqueness", "research_alignment") if not checks[k]["passed"]]
        if "uniqueness" in critical:
            status = "REJECTED"  # near-duplicate of a published article
        elif score >= self.q["approve_threshold"] and not critical:
            status = "APPROVED"
        elif score >= self.q["reject_threshold"]:
            status = "NEEDS_REVISION"
        else:
            status = "REJECTED"

        revisions = [fix for c in checks.values() for fix in c.get("fixes", [])]
        strengths = [c["label"] for c in checks.values() if c["score"] >= 0.9]
        return {
            "status": status,
            "quality_score": score,
            "critical_failures": critical,
            "checks": checks,
            "strengths": strengths,
            "revisions": revisions,
        }

    # -- individual checks -------------------------------------------------

    def _fact_coverage(self, brief: dict, stems: set[str]) -> dict:
        facts = brief.get("key_facts") or []
        missing = [f for f in facts if not coverage(f, stems)]
        ratio = 1 - len(missing) / len(facts) if facts else 1.0
        return {
            "label": "Covers the researched key facts",
            "score": round(ratio, 3),
            "passed": ratio >= self.q["fact_coverage_min"],
            "covered": len(facts) - len(missing),
            "total": len(facts),
            "missing": missing,
            "fixes": [f"State this researched fact accurately: {f}" for f in missing[:5]],
        }

    def _alignment(self, brief: dict, stems: set[str]) -> dict:
        items = brief.get("must_include") or []
        missing = [i for i in items if not coverage(i, stems, threshold=0.6)]
        ratio = 1 - len(missing) / len(items) if items else 1.0
        return {
            "label": "Covers every must-include item",
            "score": round(ratio, 3),
            "passed": ratio >= self.q["must_include_min"],
            "missing": missing,
            "fixes": [f"Add a section or paragraph that covers: {i}" for i in missing],
        }

    def _seo(self, article: dict, brief: dict, text: str, images: list[dict]) -> dict:
        kw = brief.get("primary_keyword") or (article.get("keywords") or [""])[0]
        total_words = max(1, len(words(text)))
        occurrences = phrase_count(kw, text)
        density = round(occurrences / total_words * 100, 2)
        first_para = next((p for p in text.split("\n") if len(words(p)) > 15), "")
        links = markdown_links(article["body_markdown"])
        internal = [u for u in links if is_internal_link(u, self.site["site"]["url"])]
        img_rng = self.site["content"]["image_count"]

        sub = {
            "keyword_density": (in_range(density, self.q["keyword_density"]),
                                f"Adjust use of '{kw}' to {self.q['keyword_density']['min']}-{self.q['keyword_density']['max']}% density (currently {density}%)."),
            "keyword_in_title": (phrase_count(kw, article["title"]) > 0, f"Include '{kw}' in the title."),
            "keyword_in_intro": (phrase_count(kw, first_para) > 0, f"Use '{kw}' in the first paragraph."),
            "meta_title_length": (in_range(len(article.get("meta_title", "")), self.q["meta_title"]),
                                  f"Make meta_title {self.q['meta_title']['min']}-{self.q['meta_title']['max']} characters (currently {len(article.get('meta_title', ''))})."),
            "meta_description_length": (in_range(len(article.get("meta_description", "")), self.q["meta_description"]),
                                        f"Make meta_description {self.q['meta_description']['min']}-{self.q['meta_description']['max']} characters (currently {len(article.get('meta_description', ''))})."),
            "keyword_in_meta": (phrase_count(kw, article.get("meta_description", "")) > 0, f"Include '{kw}' in meta_description."),
            "internal_links": (in_range(len(internal), self.q["internal_links"]),
                               f"Use {self.q['internal_links']['min']}-{self.q['internal_links']['max']} internal links from the provided list (currently {len(internal)})."),
            "images": (len(images) >= img_rng["min"], None),  # images aren't the writer's job
        }
        if not self.site.get("internal_links"):
            sub.pop("internal_links")
        passed = {k: ok for k, (ok, _) in sub.items()}
        ratio = sum(passed.values()) / len(passed)
        return {
            "label": "Strong on-page SEO",
            "score": round(ratio, 3),
            "passed": ratio >= 0.75,
            "primary_keyword": kw,
            "keyword_density": density,
            "internal_links": len(internal),
            "images": len(images),
            "subchecks": passed,
            "fixes": [msg for k, (ok, msg) in sub.items() if not ok and msg],
        }

    def _uniqueness(self, article: dict, text: str, recent: list[dict]) -> dict:
        mine = shingles(text)
        title_words = content_words(article["title"])
        scores = []
        for other in recent:
            body = (other.get("article") or {}).get("body_markdown", "")
            other_title = other.get("article_title") or (other.get("topic") or {}).get("title", "")
            body_sim = jaccard(mine, shingles(markdown_to_text(body))) if body else 0.0
            title_sim = jaccard(title_words, content_words(other_title))
            scores.append({"title": other_title, "body_similarity": round(body_sim, 3), "title_similarity": round(title_sim, 3)})
        worst_body = max((s["body_similarity"] for s in scores), default=0.0)
        worst_title = max((s["title_similarity"] for s in scores), default=0.0)
        limit = self.q["similarity_max"]
        passed = worst_body < limit and worst_title < 0.8
        score = 1.0 if passed else max(0.0, 1 - max(worst_body / max(limit, 1e-6), worst_title) / 2)
        similar = sorted(scores, key=lambda s: -max(s["body_similarity"], s["title_similarity"]))[:3]
        return {
            "label": "Unique compared with recent articles",
            "score": round(score, 3),
            "passed": passed,
            "max_body_similarity": worst_body,
            "max_title_similarity": worst_title,
            "most_similar": similar,
            "fixes": [] if passed else [f"Take a clearly different angle from the existing article '{similar[0]['title']}'."],
        }

    def _readability(self, article: dict, text: str) -> dict:
        wc = article.get("word_count") or len(words(text))
        target = self.site["content"]["word_count"]
        flesch = round(flesch_reading_ease(text), 1)
        content = [w for w in words(text) if w not in STOPWORDS and len(w) > 4]
        repeated = [w for w, n in Counter(content).most_common(10) if n / max(1, len(content)) > 0.02 and n > 12]
        sub = {
            "word_count": (in_range(wc, target), f"Bring the body to {target['min']}-{target['max']} words (currently {wc})."),
            "flesch": (flesch >= self.q["flesch_min"], f"Improve readability (Flesch {flesch}, target {self.q['flesch_min']}+): use shorter sentences and plainer words."),
            "repetition": (not repeated, f"Vary wording; these words are overused: {', '.join(repeated)}."),
        }
        ratio = sum(ok for ok, _ in sub.values()) / len(sub)
        return {
            "label": "Readable and the right length",
            "score": round(ratio, 3),
            "passed": ratio == 1.0,
            "word_count": wc,
            "flesch_reading_ease": flesch,
            "overused_words": repeated,
            "fixes": [msg for ok, msg in sub.values() if not ok],
        }
