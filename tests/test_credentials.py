import json

import pytest

from sanity_blogger.credentials import Credentials


class FakeSecrets:
    def __init__(self, value):
        self.value = value
        self.calls = 0

    def get_secret_value(self, SecretId):
        self.calls += 1
        if isinstance(self.value, Exception):
            raise self.value
        return {"SecretString": json.dumps(self.value)}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in ("SANITY_TOKEN", "PEXELS_API_KEY"):
        monkeypatch.delenv(key, raising=False)


def test_secret_is_fetched_once_and_cached():
    client = FakeSecrets({"sanity_token": "s1", "pexels_api_key": "p1"})
    creds = Credentials("sanity-blogger/credentials", "us-east-1", client=client)
    assert creds.get("sanity_token") == "s1" and creds.get("pexels_api_key") == "p1"
    assert creds.require("sanity_token") == "s1"
    assert client.calls == 1


def test_env_var_overrides_secret(monkeypatch):
    monkeypatch.setenv("SANITY_TOKEN", "from-env")
    creds = Credentials("x", "us-east-1", client=FakeSecrets({"sanity_token": "from-secret"}))
    assert creds.get("sanity_token") == "from-env"


def test_empty_values_are_treated_as_missing():
    creds = Credentials("x", "us-east-1", client=FakeSecrets({"sanity_token": "", "pexels_api_key": None}))
    assert creds.get("sanity_token") is None and not creds.has("pexels_api_key")


def test_require_explains_how_to_fix():
    creds = Credentials("my/secret", "us-east-1", client=FakeSecrets({}))
    with pytest.raises(KeyError) as err:
        creds.require("sanity_token")
    assert "my/secret" in str(err.value) and "SANITY_TOKEN" in str(err.value)


def test_no_secret_configured_uses_env_only(monkeypatch):
    creds = Credentials(None, "us-east-1")
    assert creds.get("sanity_token") is None
    monkeypatch.setenv("SANITY_TOKEN", "t")
    assert creds.has("sanity_token")


def test_unreachable_secret(monkeypatch):
    creds = Credentials("x", "us-east-1", client=FakeSecrets(RuntimeError("AccessDenied")))
    assert creds.has("pexels_api_key") is False  # optional features degrade quietly
    assert creds.get("pexels_api_key", default="d") == "d"
    with pytest.raises(RuntimeError):
        creds.get("sanity_token")


def test_secret_must_be_a_json_object():
    creds = Credentials("x", "us-east-1", client=FakeSecrets(["not", "an", "object"]))
    with pytest.raises(ValueError):
        creds.get("sanity_token")
