import json

import pytest

from sanity_blogger.config import Settings, SiteConfigError, load_site


def test_example_site_config_is_valid(site):
    assert site["sanity"]["dataset"] == "production"
    assert site["quality"]["weights"]["seo"] == 0.20  # defaults merged in


def test_missing_required_fields(tmp_path):
    path = tmp_path / "site.json"
    path.write_text(json.dumps({"site": {"name": ""}}))
    with pytest.raises(SiteConfigError) as err:
        load_site(path)
    assert "site.name" in str(err.value) and "site.description" in str(err.value)


def test_env_overrides(monkeypatch, tmp_path):
    path = tmp_path / "site.json"
    path.write_text(json.dumps({"site": {"name": "X", "url": "https://x.io/", "description": "d"}}))
    monkeypatch.setenv("SANITY_PROJECT_ID", "abc")
    site = load_site(path)
    assert site["sanity"]["project_id"] == "abc" and site["site"]["url"] == "https://x.io"


def test_settings_defaults_per_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "anthropic")
    monkeypatch.setenv("SENDER_EMAIL", "a@b.c")
    s = Settings.from_env()
    assert s.model_id == "claude-opus-5-5" and s.recipient_emails == ("a@b.c",)
    monkeypatch.setenv("LLM_PROVIDER", "bedrock")
    assert Settings.from_env().model_id == "anthropic.claude-opus-5-5"
    monkeypatch.setenv("APPROVAL_MODE", "yolo")
    with pytest.raises(ValueError):
        Settings.from_env()
