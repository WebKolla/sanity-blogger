"""Shared ``requests`` session with connection pooling and retries."""

from __future__ import annotations

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

USER_AGENT = "sanity-autoblogger/1.0"

_session: requests.Session | None = None


def session() -> requests.Session:
    global _session
    if _session is None:
        retry = Retry(
            total=3,
            backoff_factor=1.0,
            status_forcelist=(429, 500, 502, 503, 504),
            allowed_methods=None,  # also retry POST: Sanity mutations here are idempotent
            respect_retry_after_header=True,
        )
        adapter = HTTPAdapter(max_retries=retry, pool_connections=8, pool_maxsize=8)
        s = requests.Session()
        s.headers["User-Agent"] = USER_AGENT
        s.mount("https://", adapter)
        s.mount("http://", adapter)
        _session = s
    return _session
