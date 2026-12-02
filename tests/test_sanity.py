import json
from types import SimpleNamespace

from autoblogger.sanity import SanityPublisher, is_internal_link
from conftest import ARTICLE_MD, article_payload


class FakeHTTP:
    def __init__(self, existing=None):
        self.posts = []
        self.existing = existing or {}

    def get(self, url, **kw):
        if "/data/query/" in url:
            return Resp({"result": self.existing})
        return ImageResp()

    def post(self, url, **kw):
        self.posts.append((url, kw))
        if "/assets/images/" in url:
            return Resp({"document": {"_id": f"image-{len(self.posts)}"}})
        return Resp({"transactionId": "tx1", "results": [{"id": "x"}]})


class Resp:
    status_code = 200

    def __init__(self, data):
        self.data = data
        self.text = json.dumps(data)

    def json(self):
        return self.data

    def raise_for_status(self):
        pass


class ImageResp:
    headers = {"Content-Type": "image/jpeg"}
    raw = SimpleNamespace(read=lambda n, decode_content=True: b"\xff\xd8jpeg")

    def raise_for_status(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def publisher(site, credentials, http):
    return SanityPublisher(site, credentials, http=http)


def test_publish_builds_one_idempotent_transaction(site, credentials):
    http = FakeHTTP()
    article = article_payload()
    images = [{"url": f"https://img/{i}.jpg", "alt": f"alt {i}"} for i in range(3)]
    result = publisher(site, credentials, http).publish("wf-1", article, images, {"category": "Brewing"})

    mutate_calls = [p for p in http.posts if "/data/mutate/" in p[0]]
    assert len(mutate_calls) == 1
    mutations = mutate_calls[0][1]["json"]["mutations"]
    kinds = [next(iter(m)) for m in mutations]
    assert kinds == ["createIfNotExists", "createIfNotExists", "createOrReplace"]

    doc = mutations[-1]["createOrReplace"]
    assert doc["_id"] == "autoblog-wf-1" and doc["_type"] == "post"
    assert doc["slug"] == {"_type": "slug", "current": "pour-over-coffee-guide"}
    assert doc["mainImage"]["asset"]["_ref"].startswith("image-")
    assert doc["author"]["_ref"] == "author-acme-editorial"
    assert doc["categories"][0]["_ref"] == "category-brewing"
    assert sum(1 for b in doc["body"] if b["_type"] == "image") == 2
    assert result["url"] == "https://www.example.com/blog/pour-over-coffee-guide"
    assert mutate_calls[0][1]["headers"]["Authorization"] == "Bearer test-token"


def test_existing_author_and_category_are_reused(site, credentials):
    http = FakeHTTP(existing={"author": "abc", "category": "def"})
    publisher(site, credentials, http).publish("wf-2", article_payload(), [], {"category": "Brewing"})
    mutations = [p for p in http.posts if "/data/mutate/" in p[0]][0][1]["json"]["mutations"]
    assert len(mutations) == 1
    doc = mutations[0]["createOrReplace"]
    assert doc["author"]["_ref"] == "abc" and doc["categories"][0]["_ref"] == "def"


def test_custom_schema_mapping_and_drafts(site, credentials):
    site["sanity"].update(
        document_type="blog.post",
        published_at_format="date",
        author_multiple=True,
        extra_fields={"featured": False, "metadata._type": "metadata"},
    )
    site["sanity"]["fields"].update(
        title=None,
        slug="metadata.slug",
        seo_title="metadata.title",
        seo_description="metadata.description",
        main_image="metadata.image",
        author="authors",
        published_at="publishDate",
    )
    http = FakeHTTP()
    pub = publisher(site, credentials, http)
    pub.publish("wf-3", article_payload(), [], {"category": "Brewing"}, as_draft=True)
    doc = [p for p in http.posts if "/data/mutate/" in p[0]][0][1]["json"]["mutations"][-1]["createOrReplace"]
    assert doc["_id"] == "drafts.autoblog-wf-3"
    assert "title" not in doc
    assert doc["metadata"]["_type"] == "metadata"
    assert doc["metadata"]["slug"]["current"] == "pour-over-coffee-guide"
    assert len(doc["publishDate"]) == 10
    assert isinstance(doc["authors"], list) and doc["featured"] is False


def test_body_links_survive_conversion(site, credentials):
    http = FakeHTTP()
    doc = publisher(site, credentials, http).build_document(
        "wf", {**article_payload(), "body_markdown": ARTICLE_MD}, [], None, []
    )
    hrefs = [d["href"] for b in doc["body"] if b["_type"] == "block" for d in b["markDefs"]]
    assert "/guides" in hrefs and len(hrefs) == 3


def test_is_internal_link():
    site = "https://www.example.com"
    assert is_internal_link("/about", site)
    assert is_internal_link("https://example.com/x", site)
    assert is_internal_link("https://shop.example.com/x", site)
    assert not is_internal_link("https://notexample.com/x", site)
