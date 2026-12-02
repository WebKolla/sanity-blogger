import time
from urllib.parse import urlencode

import pytest

from conftest import article_payload
from sanity_blogger import handlers
from sanity_blogger.pipeline import hash_token

TOKEN = "secret-token"


@pytest.fixture
def pending(store, site, monkeypatch, tmp_path):
    store.create("wf-a", "test")
    store.update(
        "wf-a",
        status="awaiting_approval",
        article={**article_payload(), "word_count": 300},
        topic={"title": "T", "category": "Brewing"},
        images=[],
        validation={"status": "APPROVED", "quality_score": 0.9, "checks": {}},
        approval_token_hash=hash_token(TOKEN),
        approval_expires_at=int(time.time()) + 3600,
    )
    monkeypatch.setattr(handlers, "WorkflowStore", lambda *a, **k: store)
    monkeypatch.setattr(handlers, "cached_site", lambda path: site)
    published = []

    class Pub:
        def __init__(self, *a, **k):
            pass

        def publish(self, wid, article, images, topic, as_draft=None):
            published.append(wid)
            return {"document_id": "d", "slug": "s", "draft": False, "url": "https://www.example.com/blog/s"}

    monkeypatch.setattr(handlers, "SanityPublisher", Pub)
    return published


def get(params):
    return {"requestContext": {"http": {"method": "GET"}}, "queryStringParameters": params}


def post(params):
    return {"requestContext": {"http": {"method": "POST"}}, "body": urlencode(params), "isBase64Encoded": False}


def test_get_renders_review_page_without_side_effects(pending, store):
    resp = handlers.approval_handler(get({"id": "wf-a", "token": TOKEN}), None)
    assert resp["statusCode"] == 200
    assert 'method="post"' in resp["body"] and "Pour Over Coffee Guide" in resp["body"]
    assert store.get("wf-a")["status"] == "awaiting_approval" and pending == []


def test_wrong_token_is_rejected(pending):
    assert handlers.approval_handler(get({"id": "wf-a", "token": "nope"}), None)["statusCode"] == 403
    assert handlers.approval_handler(get({"id": "wf-a"}), None)["statusCode"] == 400


def test_approve_publishes_once(pending, store):
    resp = handlers.approval_handler(post({"id": "wf-a", "token": TOKEN, "action": "approve"}), None)
    assert resp["statusCode"] == 200 and pending == ["wf-a"]
    wf = store.get("wf-a")
    assert wf["status"] == "published" and "approval_token_hash" not in wf
    again = handlers.approval_handler(post({"id": "wf-a", "token": TOKEN, "action": "approve"}), None)
    assert "Already handled" in again["body"] and pending == ["wf-a"]


def test_decline(pending, store):
    resp = handlers.approval_handler(post({"id": "wf-a", "token": TOKEN, "action": "decline"}), None)
    assert resp["statusCode"] == 200 and store.get("wf-a")["status"] == "declined" and pending == []


def test_expired_link(pending, store):
    store.update("wf-a", approval_expires_at=int(time.time()) - 1)
    assert handlers.approval_handler(get({"id": "wf-a", "token": TOKEN}), None)["statusCode"] == 410


def test_stuck_publishing_claim_can_be_retried(pending, store, monkeypatch):
    store.update("wf-a", status="publishing")
    # Fresh claim: still locked.
    resp = handlers.approval_handler(post({"id": "wf-a", "token": TOKEN, "action": "approve"}), None)
    assert resp["statusCode"] == 409 and pending == []
    # Pretend the claim is old (the earlier attempt timed out).
    monkeypatch.setattr(handlers, "STALE_PUBLISH_SECONDS", -5)
    page = handlers.approval_handler(get({"id": "wf-a", "token": TOKEN}), None)
    assert 'method="post"' in page["body"]
    resp = handlers.approval_handler(post({"id": "wf-a", "token": TOKEN, "action": "approve"}), None)
    assert resp["statusCode"] == 200 and pending == ["wf-a"]
