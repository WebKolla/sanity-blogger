"""Topic discovery and research agents."""

import pytest

from conftest import BRIEF, FakeClaude
from sanity_blogger.agents.base import Context
from sanity_blogger.agents.research import ResearchAgent
from sanity_blogger.agents.topics import TopicDiscoveryAgent
from sanity_blogger.llm import LLM
from sanity_blogger.log import Logger
from sanity_blogger.metrics import Metrics


@pytest.fixture
def make_ctx(settings, site, store, credentials):
    def make(claude=None):
        claude = claude or FakeClaude()
        metrics = Metrics("t", "us-east-1", enabled=False)
        ctx = Context("wf-test", settings, site, credentials, LLM(settings, credentials, metrics, client=claude),
                      store, metrics, Logger("wf-test"))
        return ctx, claude

    return make


def publish(store, wid, title, category):
    store.create(wid, "test")
    store.update(wid, status="published", topic={"title": title, "category": category}, article_title=title)


def test_override_by_title_merges_bank_entry(make_ctx):
    ctx, claude = make_ctx()
    topic = TopicDiscoveryAgent(ctx).run("how to dial in ESPRESSO at home")
    assert topic["category"] == "Brewing" and topic["keywords"][0] == "how to dial in espresso"
    assert topic["selection_reason"] == "requested in trigger event" and claude.calls == []


def test_override_with_new_topic_gets_defaults(make_ctx):
    ctx, _ = make_ctx()
    topic = TopicDiscoveryAgent(ctx).run({"title": "Cold Brew at Scale"})
    assert topic["category"] == "General" and topic["keywords"] == ["cold brew at scale"]


def test_pending_articles_also_count_as_taken(make_ctx, store, site):
    ctx, _ = make_ctx()
    titles = [t["title"] for t in site["topics"]]
    publish(store, "wf-1", titles[0], "Brewing")
    store.create("wf-2", "test")
    # titles[1] is in the least-covered category, so it would win if pending articles were ignored.
    store.update("wf-2", status="awaiting_approval", topic={"title": titles[1], "category": "Coffee Basics"}, article_title="x")
    assert TopicDiscoveryAgent(ctx).run()["title"] == titles[2]


def test_generates_topic_when_bank_exhausted(make_ctx, store, site):
    ctx, claude = make_ctx()
    for i, t in enumerate(site["topics"]):
        publish(store, f"wf-{i}", t["title"], t["category"])
    topic = TopicDiscoveryAgent(ctx).run()

    assert topic["title"] == "Generated topic" and topic["selection_reason"].startswith("generated")
    prompt = claude.calls[0]["messages"][0]["content"]
    assert all(t["title"] in prompt for t in site["topics"])  # told what not to repeat
    assert "Brewing" in prompt and claude.calls[0]["output_config"]["effort"] == "low"


def test_exhausted_without_generation_raises(make_ctx, store, site):
    ctx, _ = make_ctx()
    site["generate_topics_when_exhausted"] = False
    for i, t in enumerate(site["topics"]):
        publish(store, f"wf-{i}", t["title"], t["category"])
    with pytest.raises(RuntimeError, match="add more topics"):
        TopicDiscoveryAgent(ctx).run()


def test_empty_bank_generates(make_ctx, site):
    site["topics"] = []
    ctx, _ = make_ctx()
    assert TopicDiscoveryAgent(ctx).run()["title"] == "Generated topic"


def test_research_adds_site_wide_must_include_and_keyword_fallback(make_ctx, site):
    site["content"]["must_include"] = ["practical tips", "safety notes"]

    class NoKeyword(FakeClaude):
        def _stream(self, **params):
            from conftest import FakeStream

            self.calls.append(params)
            return FakeStream({**BRIEF, "primary_keyword": "", "must_include": ["grind size"]})

    ctx, claude = make_ctx(NoKeyword())
    topic = {"title": "T", "category": "C", "keywords": ["seed kw", "other"], "angle": "fresh angle"}
    brief = ResearchAgent(ctx).run(topic)

    assert brief["must_include"] == ["grind size", "practical tips", "safety notes"]
    assert brief["primary_keyword"] == "seed kw"
    prompt = claude.calls[0]["messages"][0]["content"]
    assert "Suggested angle: fresh angle" in prompt and "safety notes" in prompt
    assert ctx.site["site"]["description"] in prompt
