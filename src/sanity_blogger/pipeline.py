"""The orchestrator: topic -> research -> write -> images -> check (-> revise) -> deliver."""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from .agents.base import Context
from .agents.checker import ContentChecker
from .agents.research import ResearchAgent
from .agents.topics import TopicDiscoveryAgent
from .agents.writer import WriterAgent
from .config import Settings
from .credentials import Credentials
from .images import ImageSourcer
from .llm import LLM
from .log import Logger
from .metrics import Metrics
from .notify import approval_email
from .sanity import SanityPublisher
from .store import WorkflowStore

# A revision is one writer call plus a check; leave room for it and for delivery.
REVISION_BUDGET_SECONDS = 330

STATUS_RANK = {"REJECTED": 0, "NEEDS_REVISION": 1, "APPROVED": 2}


def rank(validation: dict) -> tuple[int, float]:
    return STATUS_RANK.get(validation["status"], 0), float(validation["quality_score"])


def new_workflow_id() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%d-%H%M%S")
    return f"wf-{stamp}-{secrets.token_hex(3)}"


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


class Pipeline:
    def __init__(
        self,
        settings: Settings,
        site: dict,
        *,
        store: WorkflowStore | None = None,
        credentials: Credentials | None = None,
        llm_client: Any = None,
        metrics: Metrics | None = None,
        publisher_factory: Callable[..., SanityPublisher] | None = None,
        image_sourcer: ImageSourcer | None = None,
        ses: Any = None,
    ):
        self.settings = settings
        self.site = site
        self.store = store or WorkflowStore(settings.table_name, settings.aws_region, settings.workflow_ttl_days)
        self.credentials = credentials or Credentials(settings.credentials_secret, settings.aws_region)
        self.metrics = metrics or Metrics(settings.metrics_namespace, settings.aws_region, enabled=not settings.dry_run)
        self._llm_client = llm_client
        self._publisher_factory = publisher_factory or SanityPublisher
        self._image_sourcer = image_sourcer
        self._ses = ses

    # ------------------------------------------------------------------

    def run(
        self,
        trigger: str = "manual",
        topic: dict | str | None = None,
        remaining_ms: Callable[[], int] | None = None,
    ) -> dict:
        """Run one workflow. ``remaining_ms`` (Lambda's get_remaining_time_in_millis)
        lets the revision loop stop early instead of being killed by the timeout."""
        self._remaining_ms = remaining_ms
        workflow_id = new_workflow_id()
        log = Logger(workflow_id, "pipeline")
        ctx = Context(
            workflow_id=workflow_id,
            settings=self.settings,
            site=self.site,
            credentials=self.credentials,
            llm=LLM(self.settings, self.credentials, self.metrics, log.bind("llm"), client=self._llm_client),
            store=self.store,
            metrics=self.metrics,
            log=log,
        )
        started = time.monotonic()
        self.store.create(workflow_id, trigger)
        log.info("Workflow started", trigger=trigger, model=self.settings.model_id)

        try:
            result = self._run(ctx, topic)
            self.metrics.put("WorkflowSucceeded", 1, "Count")
            return result
        except Exception as exc:
            log.error("Workflow failed", error=f"{type(exc).__name__}: {exc}")
            self.store.update(workflow_id, status="failed", error=f"{type(exc).__name__}: {exc}"[:2000])
            self.metrics.put("WorkflowFailed", 1, "Count")
            raise
        finally:
            duration = time.monotonic() - started
            self.metrics.put("WorkflowDuration", duration, "Seconds")
            self.store.update(
                workflow_id,
                duration_seconds=round(duration, 1),
                usage={k: round(v, 4) if isinstance(v, float) else v for k, v in self.metrics.totals.items()},
            )
            self.metrics.flush()

    def _run(self, ctx: Context, topic_override: dict | str | None) -> dict:
        wid = ctx.workflow_id
        topic = self._step(ctx, "topic_discovery", "discovering_topic", lambda: TopicDiscoveryAgent(ctx).run(topic_override))
        self.store.update(wid, topic=topic)

        brief = self._step(ctx, "research", "researching", lambda: ResearchAgent(ctx).run(topic))
        self.store.update(wid, brief=brief)

        writer = WriterAgent(ctx)
        article = self._step(ctx, "writer", "writing", lambda: writer.write(topic, brief))

        content = self.site["content"]
        images = self._step(
            ctx,
            "images",
            "sourcing_images",
            lambda: self._images(ctx).find(article.get("image_search_terms", []), article["title"], content["image_count"]["max"]),
        )

        checker = ContentChecker(self.site)
        recent = self.store.recent("published", limit=20, include_body=True)
        validation = self._step(ctx, "content_checker", "checking", lambda: checker.check(article, brief, images, recent))

        best_article, best_validation = article, validation
        for attempt in range(1, self.settings.max_revisions + 1):
            if validation["status"] == "APPROVED" or not validation["revisions"]:
                break
            if not self._time_left(REVISION_BUDGET_SECONDS):
                ctx.log.warning("Skipping further revisions: not enough time left in this invocation")
                break
            ctx.log.info("Revising draft", attempt=attempt, score=validation["quality_score"], status=validation["status"])
            article = self._step(
                ctx, f"revision_{attempt}", "revising", lambda a=article, v=validation: writer.revise(a, brief, v["revisions"])
            )
            validation = self._step(
                ctx, f"content_checker_{attempt}", "checking", lambda a=article: checker.check(a, brief, images, recent)
            )
            if rank(validation) > rank(best_validation):
                best_article, best_validation = article, validation
        # A revision can come out worse than the draft it replaced; keep the best one.
        article, validation = best_article, best_validation

        self.metrics.put("QualityScore", validation["quality_score"] * 100, "None")
        self.metrics.put(f"Validation{validation['status'].title().replace('_', '')}", 1, "Count")
        self.store.update(
            wid,
            article=article,
            article_title=article["title"],
            images=images,
            validation=validation,
        )
        workflow = {"workflow_id": wid, "topic": topic, "article": article, "images": images, "validation": validation}
        summary = {
            "workflow_id": wid,
            "title": article["title"],
            "word_count": article["word_count"],
            "quality_score": validation["quality_score"],
            "validation_status": validation["status"],
            "estimated_cost_usd": round(self.metrics.totals["cost_usd"], 4),
        }

        if validation["status"] == "REJECTED":
            self.store.update(wid, status="rejected")
            ctx.log.warning("Article rejected by content checker", score=validation["quality_score"])
            return {**summary, "status": "rejected"}

        if self.settings.dry_run:
            self.store.update(wid, status="dry_run")
            return {**summary, "status": "dry_run", "article": article, "validation": validation}

        return {**summary, **self._deliver(ctx, workflow)}

    # ------------------------------------------------------------------

    def _deliver(self, ctx: Context, workflow: dict) -> dict:
        mode = self.settings.approval_mode
        status = workflow["validation"]["status"]

        if mode == "draft":
            result = publish_workflow(self.store, self._publisher(ctx), workflow, as_draft=True)
            return {"status": "drafted", **result}

        if mode == "auto" and status == "APPROVED":
            result = publish_workflow(self.store, self._publisher(ctx), workflow, as_draft=None)
            return {"status": "drafted" if result["draft"] else "published", **result}

        return self._request_approval(ctx, workflow)

    def _request_approval(self, ctx: Context, workflow: dict) -> dict:
        wid = workflow["workflow_id"]
        token = secrets.token_urlsafe(32)
        expires = int(time.time()) + self.settings.approval_ttl_days * 86400
        self.store.update(
            wid,
            status="awaiting_approval",
            approval_token_hash=hash_token(token),
            approval_expires_at=expires,
            expires_at=expires + 86400,
        )
        if not (self.settings.sender_email and self.settings.recipient_emails and self.settings.approval_base_url):
            ctx.log.warning(
                "Email approval not configured (SENDER_EMAIL / RECIPIENT_EMAILS / APPROVAL_BASE_URL); "
                "publish with: python -m sanity_blogger.cli publish " + wid
            )
            return {"status": "awaiting_approval", "email_sent": False}

        review_url = f"{self.settings.approval_base_url}/review?id={wid}&token={token}"
        subject, body = approval_email(self.site["site"]["name"], workflow, review_url)
        ses = self._ses
        if ses is None:
            import boto3

            ses = boto3.client("sesv2", region_name=self.settings.aws_region)
        ses.send_email(
            FromEmailAddress=self.settings.sender_email,
            Destination={"ToAddresses": list(self.settings.recipient_emails)},
            Content={"Simple": {"Subject": {"Data": subject}, "Body": {"Html": {"Data": body}}}},
        )
        self.store.update(wid, email_sent_at=datetime.now(UTC).isoformat())
        ctx.log.info("Approval email sent", recipients=len(self.settings.recipient_emails))
        return {"status": "awaiting_approval", "email_sent": True}

    # ------------------------------------------------------------------

    def _step(self, ctx: Context, agent: str, status: str, fn: Callable[[], Any]) -> Any:
        started_at = datetime.now(UTC).isoformat()
        t0 = time.monotonic()
        self.store.update(ctx.workflow_id, status=status)
        try:
            result = fn()
        except Exception as exc:
            self.store.set_agent_state(
                ctx.workflow_id,
                agent,
                {"status": "failed", "started_at": started_at, "seconds": round(time.monotonic() - t0, 2), "error": str(exc)[:1000]},
            )
            self.metrics.put("AgentFailed", 1, "Count", Agent=re.sub(r"_\d+$", "", agent))
            raise
        seconds = round(time.monotonic() - t0, 2)
        self.store.set_agent_state(
            ctx.workflow_id, agent, {"status": "completed", "started_at": started_at, "seconds": seconds}
        )
        self.metrics.put("AgentDuration", seconds, "Seconds", Agent=re.sub(r"_\d+$", "", agent))
        return result

    def _time_left(self, seconds: float) -> bool:
        remaining = getattr(self, "_remaining_ms", None)
        return remaining is None or remaining() / 1000 > seconds

    def _images(self, ctx: Context) -> ImageSourcer:
        return self._image_sourcer or ImageSourcer(self.site, self.credentials, ctx.log.bind("images"))

    def _publisher(self, ctx: Context) -> SanityPublisher:
        return self._publisher_factory(self.site, self.credentials, ctx.log.bind("sanity"))


def publish_workflow(store: WorkflowStore, publisher: SanityPublisher, workflow: dict, as_draft: bool | None) -> dict:
    """Publish a stored workflow to Sanity and record the outcome.

    ``as_draft=None`` follows ``sanity.publish_as_draft`` in site.json.
    """
    result = publisher.publish(
        workflow["workflow_id"], workflow["article"], workflow.get("images") or [], workflow["topic"], as_draft=as_draft
    )
    store.update(
        workflow["workflow_id"],
        status="drafted" if result.get("draft") else "published",
        published_at=datetime.now(UTC).isoformat(),
        sanity=result,
        remove=("expires_at", "approval_token_hash", "approval_expires_at"),
    )
    return result
