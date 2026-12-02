from decimal import Decimal

import pytest

from sanity_blogger.store import ConflictError, from_dynamo, to_dynamo


def test_decimal_round_trip():
    data = {"score": 0.87, "n": 3, "nested": [{"x": 1.5}], "s": "a"}
    stored = to_dynamo(data)
    assert stored["score"] == Decimal("0.87") and stored["nested"][0]["x"] == Decimal("1.5")
    assert from_dynamo(stored) == data
    assert isinstance(from_dynamo(Decimal("3")), int)


def test_create_is_not_overwritable(store):
    from botocore.exceptions import ClientError

    store.create("wf-1", "manual")
    with pytest.raises(ClientError):
        store.create("wf-1", "manual")
    item = store.get("wf-1")
    assert item["status"] == "initialized" and item["expires_at"] > 0 and item["agent_states"] == {}


def test_update_sets_and_removes_fields(store):
    store.create("wf-1", "manual")
    store.update("wf-1", status="checking", validation={"quality_score": 0.9})
    store.update("wf-1", remove=("expires_at",), note="x")
    item = store.get("wf-1")
    assert item["status"] == "checking" and item["validation"]["quality_score"] == 0.9
    assert "expires_at" not in item and item["note"] == "x"


def test_agent_state_is_nested(store):
    store.create("wf-1", "manual")
    store.set_agent_state("wf-1", "writer", {"status": "completed", "seconds": 1.25})
    assert store.get("wf-1")["agent_states"]["writer"] == {"status": "completed", "seconds": 1.25}


def test_transition_is_conditional(store):
    store.create("wf-1", "manual")
    store.update("wf-1", status="awaiting_approval")
    store.transition("wf-1", "awaiting_approval", "publishing")
    with pytest.raises(ConflictError):
        store.transition("wf-1", "awaiting_approval", "publishing")


def test_stale_claim_can_be_taken_over(store):
    store.create("wf-1", "manual")
    store.update("wf-1", status="publishing")
    with pytest.raises(ConflictError):
        store.transition("wf-1", "awaiting_approval", "publishing", stale_status="publishing", stale_after_seconds=3600)
    store.transition("wf-1", "awaiting_approval", "publishing", stale_status="publishing", stale_after_seconds=-5)
    assert store.get("wf-1")["status"] == "publishing"


def test_recent_is_newest_first_and_limited(store):
    for i in range(5):
        store.create(f"wf-{i}", "manual")
        store.update(f"wf-{i}", status="published", article_title=f"T{i}")
    titles = [w["article_title"] for w in store.recent("published", limit=3)]
    assert titles == ["T4", "T3", "T2"]
    assert "article" not in store.recent("published", limit=1)[0]


def test_recent_paginates_when_unlimited(store, monkeypatch):
    pages = [
        {"Items": [{"workflow_id": "a"}], "LastEvaluatedKey": {"k": 1}},
        {"Items": [{"workflow_id": "b"}], "LastEvaluatedKey": {"k": 2}},
        {"Items": [{"workflow_id": "c"}]},
    ]
    seen = []

    def fake_query(**kwargs):
        seen.append(kwargs)
        return pages[len(seen) - 1]

    monkeypatch.setattr(store.table, "query", fake_query)
    assert [w["workflow_id"] for w in store.recent("published", limit=None)] == ["a", "b", "c"]
    assert "Limit" not in seen[0] and seen[1]["ExclusiveStartKey"] == {"k": 1}


def test_recent_stops_paging_once_limit_reached(store, monkeypatch):
    calls = []

    def fake_query(**kwargs):
        calls.append(kwargs["Limit"])
        return {"Items": [{"workflow_id": "x"}] * kwargs["Limit"], "LastEvaluatedKey": {"k": 1}}

    monkeypatch.setattr(store.table, "query", fake_query)
    assert len(store.recent("published", limit=2)) == 2 and calls == [2]
