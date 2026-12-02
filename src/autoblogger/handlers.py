"""AWS Lambda entry points.

* ``workflow_handler`` - runs the pipeline (EventBridge schedule or manual invoke).
  Optional event fields: ``{"topic": "Title" | {"title": ..., "keywords": [...], "category": ...}}``.
* ``approval_handler`` - API Gateway (HTTP API) ``GET/POST /review``.
  GET renders the article with Approve/Decline buttons; only a POST changes
  anything, so link scanners and email-client prefetching can't publish posts.
"""

from __future__ import annotations

import base64
import hmac
import time
import traceback
from datetime import UTC, datetime
from urllib.parse import parse_qs

from .config import Settings, cached_site
from .credentials import Credentials
from .log import Logger
from .notify import review_page, simple_page
from .pipeline import Pipeline, hash_token, publish_workflow
from .sanity import SanityPublisher
from .store import ConflictError, WorkflowStore

# The approval Lambda may run for up to 120s; after that a "publishing" claim is stale.
STALE_PUBLISH_SECONDS = 180


def workflow_handler(event, context):
    settings = Settings.from_env()
    site = cached_site(settings.site_config_path)
    event = event or {}
    trigger = event.get("trigger") or ("schedule" if event.get("source") == "aws.scheduler" else "manual")
    try:
        remaining = getattr(context, "get_remaining_time_in_millis", None)
        result = Pipeline(settings, site).run(trigger=trigger, topic=event.get("topic"), remaining_ms=remaining)
        return {"ok": True, **{k: v for k, v in result.items() if k not in ("article", "validation")}}
    except Exception as exc:
        traceback.print_exc()
        # Return (don't raise) so async invocations aren't retried into duplicate articles.
        return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}


# ---------------------------------------------------------------------------
# Approval
# ---------------------------------------------------------------------------


def _params(event: dict) -> dict:
    params = dict(event.get("queryStringParameters") or {})
    if (event.get("requestContext", {}).get("http", {}).get("method") or event.get("httpMethod")) == "POST":
        body = event.get("body") or ""
        if event.get("isBase64Encoded"):
            body = base64.b64decode(body).decode()
        params.update({k: v[0] for k, v in parse_qs(body).items()})
    return params


def _authorise(store: WorkflowStore, params: dict) -> tuple[dict | None, dict | None]:
    workflow_id, token = params.get("id", ""), params.get("token", "")
    if not workflow_id or not token:
        return None, simple_page("Invalid link", "This review link is incomplete.", status=400)
    workflow = store.get(workflow_id)
    expected = (workflow or {}).get("approval_token_hash")
    if not workflow or not expected or not hmac.compare_digest(expected, hash_token(token)):
        if workflow and workflow.get("status") in ("published", "declined", "drafted"):
            return None, simple_page("Already handled", f"This article is already {workflow['status']}.",
                                     link=(workflow.get("sanity") or {}).get("url"))
        return None, simple_page("Link not valid", "This review link is invalid or has already been used.", status=403)
    if int(workflow.get("approval_expires_at", 0)) < time.time():
        return None, simple_page("Link expired", "This review link has expired. Trigger a new run.", status=410)
    return workflow, None


def _actionable(workflow: dict) -> bool:
    if workflow.get("status") == "awaiting_approval":
        return True
    if workflow.get("status") == "publishing":  # a previous attempt timed out
        cutoff = datetime.fromtimestamp(time.time() - STALE_PUBLISH_SECONDS, UTC).isoformat()
        return workflow.get("updated_at", "") < cutoff
    return False


def approval_handler(event, context):
    settings = Settings.from_env()
    site = cached_site(settings.site_config_path)
    store = WorkflowStore(settings.table_name, settings.aws_region)
    log = Logger(component="approval")
    method = event.get("requestContext", {}).get("http", {}).get("method") or event.get("httpMethod", "GET")
    params = _params(event)

    workflow, error = _authorise(store, params)
    if error:
        return error
    log = Logger(workflow["workflow_id"], "approval")

    if method == "GET":
        return {
            "statusCode": 200,
            "headers": {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store",
                        "X-Robots-Tag": "noindex", "Referrer-Policy": "no-referrer"},
            "body": review_page(workflow, params["token"], actionable=_actionable(workflow)),
        }

    action = params.get("action")
    if action == "decline":
        try:
            store.transition(workflow["workflow_id"], "awaiting_approval", "declined")
        except ConflictError:
            return simple_page("Already handled", "Someone else already acted on this article.", status=409)
        store.update(workflow["workflow_id"], remove=("approval_token_hash",))
        log.info("Article declined")
        return simple_page("Declined", "The article was declined and will not be published.")

    if action != "approve":
        return simple_page("Unknown action", "Use the buttons on the review page.", status=400)

    try:
        # Claim the workflow so two clicks can't publish twice. A claim left behind by a
        # timed-out attempt (status stuck in "publishing") can be taken over after a while;
        # publishing is idempotent, so retrying it is safe.
        store.transition(
            workflow["workflow_id"],
            "awaiting_approval",
            "publishing",
            stale_status="publishing",
            stale_after_seconds=STALE_PUBLISH_SECONDS,
        )
    except ConflictError:
        return simple_page("Already handled", "This article is already being published or was handled.", status=409)

    try:
        publisher = SanityPublisher(site, Credentials(settings.credentials_secret, settings.aws_region), log.bind("sanity"))
        result = publish_workflow(store, publisher, workflow, as_draft=None)
    except Exception as exc:
        traceback.print_exc()
        store.update(workflow["workflow_id"], status="awaiting_approval", publish_error=str(exc)[:1000])
        return simple_page("Publishing failed", f"{exc}. The article is still awaiting approval; try again.", status=502)

    log.info("Article published", url=result["url"])
    return simple_page("Published 🎉", "The article is live.", link=result["url"])

