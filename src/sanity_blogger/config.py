"""Runtime settings (environment) and the site profile (site.json).

Everything that is specific to *your* blog lives in ``site.json``; everything
that is specific to *your deployment* (table names, model, region, emails)
comes from environment variables, which the SAM template sets for you.
"""

from __future__ import annotations

import copy
import json
import os
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any

PACKAGE_ROOT = Path(__file__).resolve().parent
SRC_ROOT = PACKAGE_ROOT.parent

DEFAULT_MODELS = {
    # Claude in Amazon Bedrock (bedrock-mantle) uses an ``anthropic.`` prefix.
    "bedrock": "anthropic.claude-opus-5-5",
    "anthropic": "claude-opus-5-5",
}

APPROVAL_MODES = ("email", "auto", "draft")


def _env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    return value if value not in (None, "") else default


def _env_bool(name: str, default: bool = False) -> bool:
    value = _env(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Settings:
    """Deployment settings, read from environment variables."""

    aws_region: str = "us-east-1"
    table_name: str = "sanity-blogger-workflows"
    credentials_secret: str | None = "sanity-blogger/credentials"

    llm_provider: str = "bedrock"
    model_id: str = DEFAULT_MODELS["bedrock"]
    fallback_model_id: str | None = None
    llm_max_retries: int = 4

    approval_mode: str = "email"
    approval_base_url: str | None = None
    approval_ttl_days: int = 7
    sender_email: str | None = None
    recipient_emails: tuple[str, ...] = field(default_factory=tuple)

    max_revisions: int = 1
    workflow_ttl_days: int = 30
    metrics_namespace: str = "SanityBlogger"
    site_config_path: str = "site.json"
    dry_run: bool = False

    @classmethod
    def from_env(cls) -> Settings:
        provider = (_env("LLM_PROVIDER", "bedrock") or "bedrock").lower()
        if provider not in DEFAULT_MODELS:
            raise ValueError(f"LLM_PROVIDER must be one of {sorted(DEFAULT_MODELS)}, got {provider!r}")

        approval_mode = (_env("APPROVAL_MODE", "email") or "email").lower()
        if approval_mode not in APPROVAL_MODES:
            raise ValueError(f"APPROVAL_MODE must be one of {APPROVAL_MODES}, got {approval_mode!r}")

        recipients = tuple(
            r.strip() for r in (_env("RECIPIENT_EMAILS", "") or "").split(",") if r.strip()
        )
        sender = _env("SENDER_EMAIL")

        return cls(
            aws_region=_env("AWS_REGION", _env("AWS_DEFAULT_REGION", "us-east-1")),
            table_name=_env("TABLE_NAME", cls.table_name),
            credentials_secret=_env("CREDENTIALS_SECRET", cls.credentials_secret),
            llm_provider=provider,
            model_id=_env("MODEL_ID", DEFAULT_MODELS[provider]),
            fallback_model_id=_env("FALLBACK_MODEL_ID"),
            llm_max_retries=int(_env("LLM_MAX_RETRIES", "4")),
            approval_mode=approval_mode,
            approval_base_url=(_env("APPROVAL_BASE_URL") or "").rstrip("/") or None,
            approval_ttl_days=int(_env("APPROVAL_TTL_DAYS", "7")),
            sender_email=sender,
            recipient_emails=recipients or ((sender,) if sender else ()),
            max_revisions=int(_env("MAX_REVISIONS", "1")),
            workflow_ttl_days=int(_env("WORKFLOW_TTL_DAYS", "30")),
            metrics_namespace=_env("METRICS_NAMESPACE", cls.metrics_namespace),
            site_config_path=_env("SITE_CONFIG", cls.site_config_path),
            dry_run=_env_bool("DRY_RUN"),
        )


# ---------------------------------------------------------------------------
# Site profile
# ---------------------------------------------------------------------------

DEFAULT_SITE: dict[str, Any] = {
    "site": {
        "name": "",
        "url": "",
        "post_url_template": "{site_url}/blog/{slug}",
        "description": "",
        "audience": "",
        "voice": "Clear, friendly and expert. Practical over promotional.",
        "language": "en",
        "brand_guidance": "",
    },
    "content": {
        "word_count": {"min": 1500, "max": 2500},
        "must_include": [],
        "extra_instructions": "",
        "image_count": {"min": 3, "max": 5},
        "image_query_suffix": "",
    },
    "internal_links": [],
    "topics": [],
    "generate_topics_when_exhausted": True,
    "quality": {
        "approve_threshold": 0.85,
        "reject_threshold": 0.70,
        "keyword_density": {"min": 0.3, "max": 2.5},
        "meta_title": {"min": 30, "max": 60},
        "meta_description": {"min": 120, "max": 160},
        "internal_links": {"min": 2, "max": 6},
        "flesch_min": 50,
        "fact_coverage_min": 0.6,
        "must_include_min": 0.8,
        "similarity_max": 0.30,
        "weights": {
            "fact_coverage": 0.25,
            "seo": 0.20,
            "research_alignment": 0.20,
            "uniqueness": 0.20,
            "readability": 0.15,
        },
    },
    "images": {
        "providers": ["cloudinary", "pexels"],
        "cloudinary_folder": "",
        "cloudinary_tag": "",
    },
    "sanity": {
        "project_id": "",
        "dataset": "production",
        "api_version": "2025-02-19",
        "document_type": "post",
        "publish_as_draft": False,
        "fields": {
            "title": "title",
            "slug": "slug",
            "body": "body",
            "excerpt": "excerpt",
            "main_image": "mainImage",
            "published_at": "publishedAt",
            "author": "author",
            "categories": "categories",
            "seo_title": None,
            "seo_description": None,
            "keywords": None,
        },
        "published_at_format": "datetime",
        "author_multiple": False,
        "image_alt_field": "alt",
        "image_caption_field": None,
        "extra_fields": {},
        "author": {"type": "author", "name": "Editorial Team", "slug": "editorial-team"},
        "category_type": "category",
        "images_every_n_sections": 2,
    },
}


def deep_merge(base: dict, override: dict) -> dict:
    """Recursively merge ``override`` into a copy of ``base``."""
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = copy.deepcopy(value)
    return out


class SiteConfigError(ValueError):
    pass


def validate_site(site: dict) -> None:
    problems = []
    if not site["site"].get("name"):
        problems.append("site.name is required")
    if not site["site"].get("url"):
        problems.append("site.url is required")
    if not site["site"].get("description"):
        problems.append("site.description is required (it tells the writer what your blog is about)")
    if not site["topics"] and not site["generate_topics_when_exhausted"]:
        problems.append("add at least one entry to topics, or set generate_topics_when_exhausted: true")
    for i, topic in enumerate(site["topics"]):
        if not topic.get("title"):
            problems.append(f"topics[{i}].title is required")
    q = site["quality"]
    if not 0 <= q["reject_threshold"] <= q["approve_threshold"] <= 1:
        problems.append("quality thresholds must satisfy 0 <= reject_threshold <= approve_threshold <= 1")
    if problems:
        raise SiteConfigError("Invalid site config:\n  - " + "\n  - ".join(problems))


def load_site(path: str | os.PathLike | None = None) -> dict:
    """Load site.json, apply defaults and environment overrides, and validate."""
    candidate = Path(path or "site.json")
    if not candidate.is_absolute() and not candidate.exists():
        candidate = SRC_ROOT / candidate
    if not candidate.exists():
        raise SiteConfigError(
            f"Site config not found at {candidate}. Copy src/site.example.json to src/site.json "
            "and fill it in (or set SITE_CONFIG to its path)."
        )
    with open(candidate, encoding="utf-8") as fh:
        raw = json.load(fh)

    site = deep_merge(DEFAULT_SITE, raw)

    # Non-secret Sanity identifiers may also come from the environment.
    site["sanity"]["project_id"] = _env("SANITY_PROJECT_ID", site["sanity"]["project_id"])
    site["sanity"]["dataset"] = _env("SANITY_DATASET", site["sanity"]["dataset"])
    site["site"]["url"] = site["site"]["url"].rstrip("/")

    validate_site(site)
    return site


@lru_cache(maxsize=4)
def cached_site(path: str) -> dict:
    """Site config cached per Lambda container."""
    return load_site(path)
