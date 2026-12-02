from autoblogger import httpclient


def test_session_is_shared_and_retries_transient_errors(monkeypatch):
    monkeypatch.setattr(httpclient, "_session", None)
    s = httpclient.session()
    assert httpclient.session() is s
    assert s.headers["User-Agent"].startswith("sanity-autoblogger/")
    retry = s.get_adapter("https://api.sanity.io").max_retries
    assert retry.total == 3 and set(retry.status_forcelist) == {429, 500, 502, 503, 504}
    assert retry.allowed_methods is None  # POST retried too: Sanity mutations here are idempotent
    assert retry.respect_retry_after_header
