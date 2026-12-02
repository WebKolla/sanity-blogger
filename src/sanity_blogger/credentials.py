"""Bring-your-own-keys credential loading.

All secrets live in ONE AWS Secrets Manager secret (a JSON object), fetched at
most once per Lambda container. Any key can be overridden by an environment
variable of the same name in upper case, which is handy for local runs:

    {
      "sanity_token": "sk...",            # required to publish
      "pexels_api_key": "...",            # optional, stock images
      "cloudinary_cloud_name": "...",     # optional, your own image library
      "cloudinary_api_key": "...",
      "cloudinary_api_secret": "...",
      "anthropic_api_key": "..."          # only when LLM_PROVIDER=anthropic
    }
"""

from __future__ import annotations

import json
import os
import threading
from typing import Any

KNOWN_KEYS = (
    "sanity_token",
    "pexels_api_key",
    "cloudinary_cloud_name",
    "cloudinary_api_key",
    "cloudinary_api_secret",
    "anthropic_api_key",
)


class Credentials:
    def __init__(self, secret_name: str | None, region: str, client: Any = None):
        self.secret_name = secret_name
        self.region = region
        self._client = client
        self._values: dict[str, str] | None = None
        self._lock = threading.Lock()

    def _load(self) -> dict[str, str]:
        if self._values is not None:
            return self._values
        with self._lock:
            if self._values is not None:
                return self._values
            values: dict[str, str] = {}
            if self.secret_name:
                client = self._client
                if client is None:
                    import boto3

                    client = boto3.client("secretsmanager", region_name=self.region)
                response = client.get_secret_value(SecretId=self.secret_name)
                values = json.loads(response["SecretString"])
                if not isinstance(values, dict):
                    raise ValueError(f"Secret {self.secret_name} must be a JSON object")
            self._values = {k: str(v) for k, v in values.items() if v not in (None, "")}
            return self._values

    def get(self, key: str, default: str | None = None) -> str | None:
        env_value = os.environ.get(key.upper())
        if env_value:
            return env_value
        try:
            return self._load().get(key, default)
        except Exception:
            # Secret unavailable (e.g. local run without AWS). Env vars still work.
            if default is not None:
                return default
            raise

    def require(self, key: str) -> str:
        value = self.get(key)
        if not value:
            raise KeyError(
                f"Missing credential '{key}'. Add it to the '{self.secret_name}' secret "
                f"or set the {key.upper()} environment variable."
            )
        return value

    def has(self, *keys: str) -> bool:
        try:
            return all(self.get(k) for k in keys)
        except Exception:
            return False
