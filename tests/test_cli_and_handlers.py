import base64
import json
import time
from types import SimpleNamespace
from urllib.parse import urlencode

import pytest

import sanity_blogger.pipeline as pipeline_mod
import sanity_blogger.sanity as sanity_mod
import sanity_blogger.store as store_mod
from conftest import article_payload
from sanity_blogger import cli, handlers
from sanity_blogger.pipeline import hash_token


@pytest.fixture
def env(monkeypatch, site, tmp_path):
    path = tmp_path / "site_for_cli.json"
    path.write_text(json.dumps(site))
    monkeypatch.setenv("SITE_CONFIG", str(path))
    monkeypatch.setenv("CREDENTIALS_SECRET", "")
    monkeypatch.setenv("SANITY_TOKEN", "t")
    return path


# ---------------------------------------------------------------------------
# workflow_handler
# ---------------------------------------------------------------------------


class RecordingPipeline:
    runs = []
    result = {"workflow_id": "wf-x", "status": "awaiting_approval", "article": {"big": 1}, "validation": {}}

    def __init__(self, settings, site):
        pass

    def run(self, **kwargs):
        RecordingPipeline.runs.append(kwargs)
        if isinstance(self.result, Exception):
            raise self.result
        return dict(self.result)


@pytest.fixture
def recording(monkeypatch, site):
    RecordingPipeline.runs = []
    RecordingPipeline.result = dict(RecordingPipeline.result)
    monkeypatch.setattr(handlers, "Pipeline", RecordingPipeline)
    monkeypatch.setattr(handlers, "cached_site", lambda path: site)
    return RecordingPipeline


def test_workflow_handler_trims_result_and_passes_context(recording):
    ctx = SimpleNamespace(get_remaining_time_in_millis=lambda: 1234)
    out = handlers.workflow_handler({"topic": "Espresso"}, ctx)
    assert out == {"ok": True, "workflow_id": "wf-x", "status": "awaiting_approval"}
    (run,) = recording.runs
    assert run["topic"] == "Espresso" and run["trigger"] == "manual" and run["remaining_ms"]() == 1234


@pytest.mark.parametrize(
    "event, trigger",
    [({"trigger": "schedule"}, "schedule"), ({"source": "aws.scheduler"}, "schedule"), (None, "manual")],
)
def test_workflow_handler_trigger_detection(recording, event, trigger):
    handlers.workflow_handler(event, None)
    assert recording.runs[-1]["trigger"] == trigger


def test_workflow_handler_returns_error_instead_of_raising(recording):
    recording.result = RuntimeError("bedrock down")
    assert handlers.workflow_handler({}, None) == {"ok": False, "error": "RuntimeError: bedrock down"}


# ---------------------------------------------------------------------------
# approval_handler edge cases
# ---------------------------------------------------------------------------

TOKEN = "tok"


@pytest.fixture
def waiting(store, site, monkeypatch):
    store.create("wf-a", "test")
    store.update(
        "wf-a",
        status="awaiting_approval",
        article={**article_payload(), "word_count": 300},
        topic={"title": "T", "category": "C"},
        images=[],
        validation={"status": "APPROVED", "quality_score": 0.9, "checks": {}},
        approval_token_hash=hash_token(TOKEN),
        approval_expires_at=int(time.time()) + 3600,
    )
    monkeypatch.setattr(handlers, "WorkflowStore", lambda *a, **k: store)
    monkeypatch.setattr(handlers, "cached_site", lambda path: site)
    return store


def post_event(params, b64=False):
    body = urlencode(params)
    if b64:
        body = base64.b64encode(body.encode()).decode()
    return {"requestContext": {"http": {"method": "POST"}}, "body": body, "isBase64Encoded": b64}


def test_publish_failure_restores_approval_state(waiting, monkeypatch):
    class Failing:
        def __init__(self, *a, **k):
            pass

        def publish(self, *a, **k):
            raise RuntimeError("Sanity 500")

    monkeypatch.setattr(handlers, "SanityPublisher", Failing)
    resp = handlers.approval_handler(post_event({"id": "wf-a", "token": TOKEN, "action": "approve"}, b64=True), None)
    assert resp["statusCode"] == 502 and "Sanity 500" in resp["body"]
    wf = waiting.get("wf-a")
    assert wf["status"] == "awaiting_approval" and wf["publish_error"] == "Sanity 500"
    assert wf["approval_token_hash"] == hash_token(TOKEN)  # can retry with the same link


def test_unknown_action(waiting):
    resp = handlers.approval_handler(post_event({"id": "wf-a", "token": TOKEN, "action": "nuke"}), None)
    assert resp["statusCode"] == 400 and waiting.get("wf-a")["status"] == "awaiting_approval"


def test_unknown_workflow(waiting):
    event = {"requestContext": {"http": {"method": "GET"}}, "queryStringParameters": {"id": "nope", "token": TOKEN}}
    assert handlers.approval_handler(event, None)["statusCode"] == 403


def test_review_page_escapes_model_output(waiting):
    waiting.update("wf-a", article={**article_payload(), "title": "<img src=x onerror=alert(1)>", "word_count": 1})
    event = {"requestContext": {"http": {"method": "GET"}}, "queryStringParameters": {"id": "wf-a", "token": TOKEN}}
    body = handlers.approval_handler(event, None)["body"]
    assert "<img src=x" not in body and "&lt;img src=x" in body


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def test_check_config(env, capsys):
    assert cli.main(["check-config"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["site"]["site"]["name"] == "Acme Coffee Co." and out["settings"]["llm_provider"] == "bedrock"


def test_cli_show_and_missing(env, store, monkeypatch, capsys):
    monkeypatch.setattr(store_mod, "WorkflowStore", lambda *a, **k: store)
    store.create("wf-1", "cli")
    assert cli.main(["show", "wf-1"]) == 0
    assert json.loads(capsys.readouterr().out)["workflow_id"] == "wf-1"
    assert cli.main(["show", "nope"]) == 1


def test_cli_run_dry_run_prints_article(env, store, monkeypatch, capsys):
    seen = {}

    class P:
        def __init__(self, settings, site, store=None):
            seen["dry_run"] = settings.dry_run

        def run(self, trigger, topic):
            seen.update(trigger=trigger, topic=topic)
            return {"workflow_id": "wf", "status": "dry_run", "article": {"title": "T", "body_markdown": "Body"},
                    "validation": {"status": "APPROVED"}}

    monkeypatch.setattr(store_mod, "WorkflowStore", lambda *a, **k: store)
    monkeypatch.setattr(pipeline_mod, "Pipeline", P)
    assert cli.main(["run", "--dry-run", "--topic", "Espresso"]) == 0
    assert seen == {"dry_run": True, "trigger": "cli", "topic": "Espresso"}
    out = capsys.readouterr().out
    assert "# T" in out and "Body" in out and "quality checks" in out


@pytest.mark.parametrize("flag, expected", [([], None), (["--draft"], True)])
def test_cli_publish(env, store, monkeypatch, capsys, flag, expected):
    calls = []

    class Pub:
        def __init__(self, *a, **k):
            pass

        def publish(self, wid, article, images, topic, as_draft=None):
            calls.append(as_draft)
            return {"document_id": "d", "slug": "s", "draft": bool(as_draft), "url": "u"}

    monkeypatch.setattr(store_mod, "WorkflowStore", lambda *a, **k: store)
    monkeypatch.setattr(sanity_mod, "SanityPublisher", Pub)
    store.create("wf-1", "cli")
    assert cli.main(["publish", "wf-1", *flag]) == 1  # no article yet
    store.update("wf-1", article=article_payload(), topic={"title": "T", "category": "C"}, images=[])
    assert cli.main(["publish", "wf-1", *flag]) == 0
    assert calls == [expected]
    assert store.get("wf-1")["status"] == ("drafted" if expected else "published")
