from dataclasses import replace

import pytest

from conftest import FakeClaude, article_payload
from sanity_blogger.metrics import Metrics, estimate_cost_usd
from sanity_blogger.pipeline import Pipeline, hash_token


class StaticImages:
    def __init__(self, n=3):
        self.n = n

    def find(self, terms, alt, limit):
        return [{"url": f"https://img/{i}.jpg", "alt": alt} for i in range(self.n)]


class FakeSES:
    def __init__(self):
        self.sent = []

    def send_email(self, **kw):
        self.sent.append(kw)
        return {"MessageId": "m1"}


class FakePublisher:
    published = []

    def __init__(self, *a, **kw):
        pass

    def publish(self, workflow_id, article, images, topic, as_draft=None):
        FakePublisher.published.append((workflow_id, as_draft))
        return {"document_id": f"sanity-blogger-{workflow_id}", "slug": article["slug"], "draft": bool(as_draft), "url": "https://e/x"}


def make_pipeline(settings, site, store, credentials, claude=None, images=3, ses=None):
    return Pipeline(
        settings,
        site,
        store=store,
        credentials=credentials,
        llm_client=claude or FakeClaude(),
        metrics=Metrics("test", "us-east-1", enabled=False),
        publisher_factory=FakePublisher,
        image_sourcer=StaticImages(images),
        ses=ses or FakeSES(),
    )


def test_email_mode_stores_hashed_token_and_sends_email(settings, site, store, credentials):
    settings = replace(settings, sender_email="me@example.com", recipient_emails=("me@example.com",),
                       approval_base_url="https://api.example")
    ses = FakeSES()
    claude = FakeClaude()
    result = make_pipeline(settings, site, store, credentials, claude=claude, ses=ses).run()

    assert result["status"] == "awaiting_approval" and result["email_sent"] is True
    assert result["validation_status"] == "APPROVED"
    wf = store.get(result["workflow_id"])
    assert wf["status"] == "awaiting_approval"
    assert len(wf["approval_token_hash"]) == 64
    assert wf["agent_states"]["writer"]["status"] == "completed"
    # The token in the email is the pre-image of the stored hash; the raw token is never stored.
    html = ses.sent[0]["Content"]["Simple"]["Body"]["Html"]["Data"]
    token = html.split("token=")[1].split('"')[0]
    assert hash_token(token) == wf["approval_token_hash"] and token not in str(wf)
    # No temperature (rejected by current models); structured output on every call.
    assert all("temperature" not in c and c["output_config"]["format"]["type"] == "json_schema" for c in claude.calls)
    assert [c["output_config"]["effort"] for c in claude.calls] == ["medium", "high"]


def test_auto_mode_publishes_approved_articles(settings, site, store, credentials):
    FakePublisher.published.clear()
    result = make_pipeline(replace(settings, approval_mode="auto"), site, store, credentials).run()
    assert result["status"] == "published"
    # None = follow sanity.publish_as_draft from site.json
    assert FakePublisher.published == [(result["workflow_id"], None)]
    wf = store.get(result["workflow_id"])
    assert wf["status"] == "published" and "expires_at" not in wf


def test_draft_mode(settings, site, store, credentials):
    FakePublisher.published.clear()
    result = make_pipeline(replace(settings, approval_mode="draft"), site, store, credentials).run()
    assert result["status"] == "drafted" and FakePublisher.published[0][1] is True


def test_revision_loop_runs_when_checks_fail(settings, site, store, credentials):
    weak = article_payload("## Only\n\nA very short article about pour over coffee guide.")
    claude = FakeClaude(article=weak)
    result = make_pipeline(replace(settings, max_revisions=2), site, store, credentials, claude=claude).run()
    writer_calls = [c for c in claude.calls if "body_markdown" in c["output_config"]["format"]["schema"]["properties"]]
    assert len(writer_calls) == 3  # first draft + 2 revisions
    assert "PROBLEMS TO FIX" in writer_calls[1]["messages"][0]["content"]
    assert result["status"] == "rejected"
    assert store.get(result["workflow_id"])["status"] == "rejected"


def test_explicit_topic_and_topic_rotation(settings, site, store, credentials):
    p = make_pipeline(replace(settings, approval_mode="auto"), site, store, credentials)
    first = p.run(topic="The Complete Guide to Pour-Over Coffee")
    assert store.get(first["workflow_id"])["topic"]["category"] == "Brewing"
    # Published topics are not picked again; the next pick is from the least-covered category.
    second = p.run()
    assert store.get(second["workflow_id"])["topic"]["title"] == "Light vs Dark Roast: What Actually Changes in the Cup"


def test_failure_is_recorded(settings, site, store, credentials):
    class Broken(FakeClaude):
        def _stream(self, **params):
            raise RuntimeError("boom")

    p = make_pipeline(settings, site, store, credentials, claude=Broken())
    with pytest.raises(RuntimeError):
        p.run()
    (failed,) = store.recent("failed")
    wf = store.get(failed["workflow_id"])
    assert "boom" in wf["error"] and wf["agent_states"]["research"]["status"] == "failed"


def test_refusal_uses_fallback_model(settings, site, store, credentials):
    from conftest import FakeStream

    class Refuses(FakeClaude):
        def _stream(self, **params):
            if params["model"] == "primary":
                self.calls.append(params)
                return FakeStream({}, stop_reason="refusal")
            return super()._stream(**params)

    claude = Refuses()
    s = replace(settings, model_id="primary", fallback_model_id="backup", approval_mode="auto")
    result = make_pipeline(s, site, store, credentials, claude=claude).run()
    assert result["status"] == "published"
    assert [c["model"] for c in claude.calls][:2] == ["primary", "backup"]


def test_cost_estimate():
    assert estimate_cost_usd("anthropic.claude-opus-5-5", 1_000_000, 1_000_000) == pytest.approx(24.0)
    assert estimate_cost_usd("claude-sonnet-5-5", 1_000_000, 0) == pytest.approx(2.0)
    assert estimate_cost_usd("unknown-model", 10, 10) == 0.0


def test_worse_revision_does_not_replace_better_draft(settings, site, store, credentials):
    good = article_payload()
    # First draft: decent body, weak metadata -> NEEDS_REVISION.
    good["meta_description"] = "Too short."
    good["meta_title"] = "Short"
    bad = article_payload("## Only\n\nA very short article about pour over coffee guide.")

    class GetsWorse(FakeClaude):
        drafts = [good, bad]

        def _stream(self, **params):
            if "body_markdown" in params["output_config"]["format"]["schema"]["properties"]:
                self.calls.append(params)
                from conftest import FakeStream

                return FakeStream(self.drafts.pop(0))
            return super()._stream(**params)

    result = make_pipeline(settings, site, store, credentials, claude=GetsWorse()).run()
    assert GetsWorse.drafts == []  # the revision really ran
    assert result["validation_status"] == "NEEDS_REVISION"
    assert store.get(result["workflow_id"])["article"]["meta_description"] == "Too short."


def test_revisions_skipped_when_short_on_time(settings, site, store, credentials):
    weak = article_payload("## Only\n\nA very short article about pour over coffee guide.")
    claude = FakeClaude(article=weak)
    make_pipeline(replace(settings, max_revisions=3), site, store, credentials, claude=claude).run(remaining_ms=lambda: 60_000)
    writer_calls = [c for c in claude.calls if "body_markdown" in c["output_config"]["format"]["schema"]["properties"]]
    assert len(writer_calls) == 1


def test_auto_mode_respects_publish_as_draft(settings, site, store, credentials):
    from sanity_blogger.sanity import SanityPublisher

    site["sanity"]["publish_as_draft"] = True

    class DraftAwarePublisher(FakePublisher):
        def publish(self, workflow_id, article, images, topic, as_draft=None):
            draft = site["sanity"]["publish_as_draft"] if as_draft is None else as_draft
            return {"document_id": "drafts.x", "slug": "s", "draft": draft, "url": "u"}

    assert SanityPublisher  # the real publisher resolves None the same way (see test_sanity)
    p = make_pipeline(replace(settings, approval_mode="auto"), site, store, credentials)
    p._publisher_factory = DraftAwarePublisher
    result = p.run()
    assert result["status"] == "drafted" and store.get(result["workflow_id"])["status"] == "drafted"
