import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

os.environ.setdefault("AWS_DEFAULT_REGION", "us-east-1")
os.environ.setdefault("AWS_ACCESS_KEY_ID", "testing")
os.environ.setdefault("AWS_SECRET_ACCESS_KEY", "testing")

from sanity_blogger.config import Settings, load_site  # noqa: E402
from sanity_blogger.credentials import Credentials  # noqa: E402

SITE_URL = "https://www.example.com"

ARTICLE_MD = """# Pour-Over Coffee Guide

A good pour over coffee guide starts with fresh beans and a steady hand. This pour over coffee guide walks
you through grind size, water temperature and timing so you can brew a balanced cup every morning.

## Why pour-over is worth learning

Pour-over gives you control. You decide how fast water meets the coffee, which changes extraction.
Water between 92 and 96 degrees Celsius extracts sweetness without harsh bitterness.
A ratio of about 1:16 coffee to water is a reliable starting point.

## What you need

- A dripper such as a V60
- A burr grinder, see our [coffee grinders](https://www.example.com/shop/grinders)
- Fresh [single-origin coffee beans](https://www.example.com/shop/single-origin)
- A kettle and scale

## Step by step

1. Rinse the paper filter with hot water.
2. Add 15 g of medium-fine coffee.
3. Bloom with 30 g of water for 30 seconds.
4. Pour slowly to 250 g in total.

## Practical tips

Keep your pours gentle. Grind finer if the brew runs fast. Grind coarser if it tastes bitter.
Read more in our [brewing guides](/guides).

## Conclusion

Practise the same recipe for a week, change one thing at a time, and write down what you taste.
"""


@pytest.fixture
def site(tmp_path):
    raw = json.loads((ROOT / "src" / "site.example.json").read_text())
    raw["sanity"]["project_id"] = "testproj"
    raw["content"]["word_count"] = {"min": 150, "max": 2500}
    path = tmp_path / "site.json"
    path.write_text(json.dumps(raw))
    return load_site(path)


@pytest.fixture
def settings():
    return Settings(table_name="sanity-blogger-test", credentials_secret=None, max_revisions=1)


@pytest.fixture
def credentials(monkeypatch):
    monkeypatch.setenv("SANITY_TOKEN", "test-token")
    return Credentials(secret_name=None, region="us-east-1")


@pytest.fixture
def table():
    import boto3
    from moto import mock_aws

    with mock_aws():
        ddb = boto3.resource("dynamodb", region_name="us-east-1")
        tbl = ddb.create_table(
            TableName="sanity-blogger-test",
            BillingMode="PAY_PER_REQUEST",
            AttributeDefinitions=[
                {"AttributeName": "workflow_id", "AttributeType": "S"},
                {"AttributeName": "status", "AttributeType": "S"},
                {"AttributeName": "created_at", "AttributeType": "S"},
            ],
            KeySchema=[{"AttributeName": "workflow_id", "KeyType": "HASH"}],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": "status-created_at-index",
                    "KeySchema": [
                        {"AttributeName": "status", "KeyType": "HASH"},
                        {"AttributeName": "created_at", "KeyType": "RANGE"},
                    ],
                    "Projection": {"ProjectionType": "ALL"},
                }
            ],
        )
        yield tbl


@pytest.fixture
def store(table):
    from sanity_blogger.store import WorkflowStore

    return WorkflowStore("sanity-blogger-test", "us-east-1", table=table)


# ---------------------------------------------------------------------------
# Fake Claude client
# ---------------------------------------------------------------------------

BRIEF = {
    "search_intent": "Learn to brew pour-over coffee at home.",
    "primary_keyword": "pour over coffee guide",
    "secondary_keywords": ["v60 recipe", "pour over ratio"],
    "key_facts": [
        "Water between 92 and 96 degrees Celsius extracts sweetness",
        "A ratio of about 1:16 coffee to water is a reliable starting point",
        "Blooming releases carbon dioxide trapped in fresh coffee",
    ],
    "practical_points": ["Rinse the filter", "Grind medium-fine"],
    "unique_angle": "Change one variable at a time.",
    "outline": ["Why", "What you need", "Steps", "Tips"],
    "must_include": ["practical tips", "grind size"],
    "faq": ["How much coffee per cup?"],
}


def article_payload(markdown=ARTICLE_MD):
    return {
        "title": "Pour Over Coffee Guide: Brew a Better Cup at Home",
        "slug": "pour-over-coffee-guide",
        "meta_title": "Pour Over Coffee Guide: Ratios, Grind and Technique",
        "meta_description": "Our pour over coffee guide covers grind size, water temperature, ratios and timing so you can brew a sweet, balanced cup at home every morning.",
        "excerpt": "Everything you need to brew great pour-over coffee.",
        "keywords": ["pour over coffee guide", "v60 recipe"],
        "image_search_terms": ["pour over coffee", "coffee grinder"],
        "body_markdown": markdown,
    }


class FakeStream:
    def __init__(self, payload, stop_reason="end_turn"):
        self.message = SimpleNamespace(
            stop_reason=stop_reason,
            stop_details=None,
            content=[SimpleNamespace(type="text", text=json.dumps(payload))],
            usage=SimpleNamespace(input_tokens=1000, output_tokens=500),
        )

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get_final_message(self):
        return self.message


class FakeClaude:
    """Answers based on which schema the request asks for."""

    def __init__(self, article=None):
        self.calls = []
        self.article = article or article_payload()
        self.messages = SimpleNamespace(stream=self._stream)

    def _stream(self, **params):
        self.calls.append(params)
        props = params["output_config"]["format"]["schema"]["properties"]
        if "body_markdown" in props:
            return FakeStream(self.article)
        if "key_facts" in props:
            return FakeStream(BRIEF)
        if "angle" in props:
            return FakeStream({"title": "Generated topic", "category": "Brewing", "keywords": ["x"], "angle": ""})
        raise AssertionError(f"unexpected schema {props}")


@pytest.fixture
def fake_claude():
    return FakeClaude()
