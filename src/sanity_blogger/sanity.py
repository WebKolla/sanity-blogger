"""Publish articles to Sanity via the HTTP API.

Works with any Sanity schema: ``site.json -> sanity.fields`` maps the logical
fields (title, slug, body, ...) to your schema's field paths, including
dotted paths for nested objects (``"metadata.slug"``). Set a field to ``null``
to leave it out.

Publishing is a single, idempotent transaction: the document id is derived
from the workflow id, so retrying or double-clicking "approve" can never
create duplicate posts.
"""

from __future__ import annotations

import json
import mimetypes
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlparse

from .credentials import Credentials
from .httpclient import session
from .log import Logger
from .portable_text import interleave_images, markdown_to_portable_text, new_key, slugify

MAX_IMAGE_BYTES = 15 * 1024 * 1024


class SanityError(RuntimeError):
    pass


def set_path(doc: dict, path: str | None, value: Any) -> None:
    if not path or value is None:
        return
    parts = path.split(".")
    target = doc
    for part in parts[:-1]:
        target = target.setdefault(part, {})
    target[parts[-1]] = value


class SanityPublisher:
    def __init__(self, site: dict, credentials: Credentials, log: Logger | None = None, http: Any = None):
        self.cfg = site["sanity"]
        self.site = site
        self.credentials = credentials
        self.log = log or Logger(component="sanity")
        self.http = http or session()
        if not self.cfg.get("project_id"):
            raise SanityError("sanity.project_id is not set (site.json or SANITY_PROJECT_ID)")
        self.base = f"https://{self.cfg['project_id']}.api.sanity.io/v{self.cfg['api_version']}"
        self.dataset = self.cfg["dataset"]

    @property
    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.credentials.require('sanity_token')}"}

    # -- public API -------------------------------------------------------

    def publish(self, workflow_id: str, article: dict, images: list[dict], topic: dict, as_draft: bool | None = None) -> dict:
        as_draft = self.cfg.get("publish_as_draft", False) if as_draft is None else as_draft
        uploaded = self.upload_images(images)

        author_id, category_ids, ref_mutations = self._resolve_refs(topic.get("category"))
        doc = self.build_document(workflow_id, article, uploaded, author_id, category_ids)
        if as_draft:
            doc["_id"] = f"drafts.{doc['_id']}"

        result = self._mutate(ref_mutations + [{"createOrReplace": doc}])
        self.log.info("Published to Sanity", document_id=doc["_id"], draft=as_draft, images=len(uploaded))
        slug = article["slug"]
        return {
            "document_id": doc["_id"],
            "slug": slug,
            "draft": as_draft,
            "url": self.site["site"]["post_url_template"].format(site_url=self.site["site"]["url"], slug=slug),
            "transaction_id": result.get("transactionId"),
        }

    def upload_images(self, images: list[dict]) -> list[dict]:
        """Upload in parallel; skip (and log) any image that fails."""
        if not images:
            return []
        with ThreadPoolExecutor(max_workers=min(4, len(images))) as pool:
            results = list(pool.map(self._upload_one, images))
        return [r for r in results if r]

    def build_document(
        self,
        workflow_id: str,
        article: dict,
        uploaded_images: list[dict],
        author_id: str | None,
        category_ids: list[str],
    ) -> dict:
        fields = self.cfg["fields"]
        doc: dict = {"_id": f"sanity-blogger-{slugify(workflow_id)}", "_type": self.cfg["document_type"]}

        main_image, inline_images = (uploaded_images[0], uploaded_images[1:]) if uploaded_images else (None, [])
        body = markdown_to_portable_text(article["body_markdown"], drop_title=article["title"])
        body = interleave_images(
            body,
            [{"_key": new_key(), **img} for img in inline_images],
            self.cfg.get("images_every_n_sections", 2),
        )

        now = datetime.now(UTC)
        published_at = now.strftime("%Y-%m-%d") if self.cfg.get("published_at_format") == "date" else now.isoformat()

        set_path(doc, fields.get("title"), article["title"])
        set_path(doc, fields.get("slug"), {"_type": "slug", "current": article["slug"]})
        set_path(doc, fields.get("body"), body)
        set_path(doc, fields.get("excerpt"), article.get("excerpt"))
        set_path(doc, fields.get("main_image"), main_image)
        set_path(doc, fields.get("published_at"), published_at)
        set_path(doc, fields.get("seo_title"), article.get("meta_title"))
        set_path(doc, fields.get("seo_description"), article.get("meta_description"))
        set_path(doc, fields.get("keywords"), article.get("keywords"))

        if author_id and fields.get("author"):
            ref = {"_type": "reference", "_ref": author_id}
            set_path(doc, fields["author"], [{**ref, "_key": new_key()}] if self.cfg.get("author_multiple") else ref)
        if category_ids and fields.get("categories"):
            set_path(
                doc,
                fields["categories"],
                [{"_type": "reference", "_ref": cid, "_key": new_key()} for cid in category_ids],
            )
        for path, value in (self.cfg.get("extra_fields") or {}).items():
            set_path(doc, path, value)
        return doc

    # -- internals --------------------------------------------------------

    def _upload_one(self, image: dict) -> dict | None:
        try:
            with self.http.get(image["url"], timeout=30, stream=True) as resp:
                resp.raise_for_status()
                data = resp.raw.read(MAX_IMAGE_BYTES + 1, decode_content=True)
                content_type = resp.headers.get("Content-Type", "image/jpeg").split(";")[0]
            if len(data) > MAX_IMAGE_BYTES:
                raise SanityError("image larger than 15 MB")
            ext = mimetypes.guess_extension(content_type) or ".jpg"
            name = slugify(image.get("alt", "image"))[:60] or "image"
            upload = self.http.post(
                f"{self.base}/assets/images/{self.dataset}",
                params={"filename": f"{name}{ext}"},
                headers={**self._headers, "Content-Type": content_type},
                data=data,
                timeout=60,
            )
            upload.raise_for_status()
            asset_id = upload.json()["document"]["_id"]
        except Exception as exc:
            self.log.warning("Image upload failed", url=image.get("url"), error=str(exc))
            return None

        obj = {"_type": "image", "asset": {"_type": "reference", "_ref": asset_id}}
        set_path(obj, self.cfg.get("image_alt_field"), image.get("alt"))
        set_path(obj, self.cfg.get("image_caption_field"), image.get("credit") or None)
        return obj

    def _resolve_refs(self, category: str | None) -> tuple[str | None, list[str], list[dict]]:
        """Find (or prepare creation of) the author and category documents in one query."""
        mutations: list[dict] = []
        author_cfg = self.cfg.get("author") or {}
        want_author = bool(self.cfg["fields"].get("author") and author_cfg.get("name"))
        want_category = bool(self.cfg["fields"].get("categories") and category)
        if not (want_author or want_category):
            return None, [], []

        author_slug = author_cfg.get("slug") or slugify(author_cfg.get("name", ""))
        category_slug = slugify(category) if category else ""
        query = (
            "{"
            '"author": *[_type == $authorType && slug.current == $authorSlug][0]._id,'
            '"category": *[_type == $categoryType && slug.current == $categorySlug][0]._id'
            "}"
        )
        # GROQ parameters are passed JSON-encoded, never interpolated into the query.
        params = {
            "$authorType": json.dumps(author_cfg.get("type", "author")),
            "$authorSlug": json.dumps(author_slug),
            "$categoryType": json.dumps(self.cfg.get("category_type", "category")),
            "$categorySlug": json.dumps(category_slug),
        }
        resp = self.http.get(
            f"{self.base}/data/query/{self.dataset}",
            params={"query": query, **params},
            headers=self._headers,
            timeout=20,
        )
        resp.raise_for_status()
        found = resp.json().get("result") or {}

        author_id = None
        if want_author:
            author_id = found.get("author") or f"author-{author_slug}"
            if not found.get("author"):
                mutations.append(
                    {
                        "createIfNotExists": {
                            "_id": author_id,
                            "_type": author_cfg.get("type", "author"),
                            "name": author_cfg["name"],
                            "slug": {"_type": "slug", "current": author_slug},
                        }
                    }
                )

        category_ids: list[str] = []
        if want_category:
            category_id = found.get("category") or f"category-{category_slug}"
            category_ids.append(category_id)
            if not found.get("category"):
                mutations.append(
                    {
                        "createIfNotExists": {
                            "_id": category_id,
                            "_type": self.cfg.get("category_type", "category"),
                            "title": category,
                            "slug": {"_type": "slug", "current": category_slug},
                        }
                    }
                )
        return author_id, category_ids, mutations

    def _mutate(self, mutations: list[dict]) -> dict:
        resp = self.http.post(
            f"{self.base}/data/mutate/{self.dataset}",
            params={"returnIds": "true", "visibility": "sync"},
            headers={**self._headers, "Content-Type": "application/json"},
            json={"mutations": mutations},
            timeout=60,
        )
        if resp.status_code >= 400:
            raise SanityError(f"Sanity mutation failed ({resp.status_code}): {resp.text[:500]}")
        return resp.json()


def is_internal_link(url: str, site_url: str) -> bool:
    if url.startswith("/"):
        return True
    host = urlparse(url).netloc.lower().removeprefix("www.")
    site_host = urlparse(site_url).netloc.lower().removeprefix("www.")
    return bool(host) and (host == site_host or host.endswith("." + site_host))
