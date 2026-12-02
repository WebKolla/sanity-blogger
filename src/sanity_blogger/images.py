"""Image sourcing: your own Cloudinary library first, Pexels stock as fallback.

Both providers are optional. With neither configured the article is still
written; the quality check simply scores the image count lower.
"""

from __future__ import annotations

import random
from typing import Any

from .credentials import Credentials
from .httpclient import session
from .log import Logger


class ImageSourcer:
    def __init__(self, site: dict, credentials: Credentials, log: Logger | None = None, http: Any = None):
        self.site = site
        self.credentials = credentials
        self.log = log or Logger(component="images")
        self.http = http or session()

    def find(self, search_terms: list[str], alt_fallback: str, limit: int) -> list[dict]:
        providers = self.site["images"].get("providers", ["cloudinary", "pexels"])
        suffix = self.site["content"].get("image_query_suffix", "").strip()
        terms = [t for t in search_terms if t.strip()][:5] or [alt_fallback]
        images: list[dict] = []
        seen: set[str] = set()

        for provider in providers:
            if len(images) >= limit:
                break
            try:
                if provider == "cloudinary" and self.credentials.has(
                    "cloudinary_cloud_name", "cloudinary_api_key", "cloudinary_api_secret"
                ):
                    found = self._cloudinary(terms, limit - len(images), alt_fallback)
                elif provider == "pexels" and self.credentials.has("pexels_api_key"):
                    found = self._pexels(terms, suffix, limit - len(images))
                else:
                    continue
            except Exception as exc:
                self.log.warning("Image provider failed", provider=provider, error=str(exc))
                continue
            for image in found:
                if image["url"] not in seen:
                    seen.add(image["url"])
                    images.append(image)
            self.log.info("Images sourced", provider=provider, count=len(found))

        return images[:limit]

    # -- providers --------------------------------------------------------

    def _cloudinary(self, terms: list[str], limit: int, alt_fallback: str) -> list[dict]:
        cloud = self.credentials.require("cloudinary_cloud_name")
        auth = (self.credentials.require("cloudinary_api_key"), self.credentials.require("cloudinary_api_secret"))
        base = ["resource_type:image"]
        if self.site["images"].get("cloudinary_folder"):
            base.append(f'folder="{self.site["images"]["cloudinary_folder"]}"')
        if self.site["images"].get("cloudinary_tag"):
            base.append(f'tags="{self.site["images"]["cloudinary_tag"]}"')

        term_expr = " OR ".join(f'tags:"{t}" OR context.alt:"{t}"' for t in terms)
        expressions = [" AND ".join(base + [f"({term_expr})"]), " AND ".join(base)]

        resources: list[dict] = []
        for expression in expressions:
            response = self.http.post(
                f"https://api.cloudinary.com/v1_1/{cloud}/resources/search",
                json={"expression": expression, "max_results": 50, "with_field": ["context"]},
                auth=auth,
                timeout=15,
            )
            response.raise_for_status()
            resources = response.json().get("resources", [])
            if resources:
                break

        picked = random.sample(resources, min(limit, len(resources)))
        images = []
        for res in picked:
            context = (res.get("context") or {}).get("custom", {}) if isinstance(res.get("context"), dict) else {}
            images.append(
                {
                    "url": res.get("secure_url")
                    or f"https://res.cloudinary.com/{cloud}/image/upload/{res['public_id']}",
                    "alt": context.get("alt") or context.get("caption") or alt_fallback,
                    "credit": context.get("credit", ""),
                    "credit_url": "",
                    "source": "cloudinary",
                }
            )
        return images

    def _pexels(self, terms: list[str], suffix: str, limit: int) -> list[dict]:
        key = self.credentials.require("pexels_api_key")
        images: list[dict] = []
        per_term = max(1, -(-limit // len(terms)))  # ceil division
        for term in terms:
            if len(images) >= limit:
                break
            query = f"{term} {suffix}".strip()
            response = self.http.get(
                "https://api.pexels.com/v1/search",
                headers={"Authorization": key},
                params={"query": query, "per_page": per_term + 2, "orientation": "landscape"},
                timeout=15,
            )
            response.raise_for_status()
            for photo in response.json().get("photos", [])[:per_term]:
                images.append(
                    {
                        "url": photo["src"]["large2x"],
                        "alt": photo.get("alt") or term,
                        "credit": f"Photo by {photo['photographer']} on Pexels",
                        "credit_url": photo.get("url") or photo.get("photographer_url", ""),
                        "source": "pexels",
                    }
                )
        return images[:limit]
