import pytest

from sanity_blogger.images import ImageSourcer


class Resp:
    def __init__(self, data, status=200):
        self.data = data
        self.status = status

    def json(self):
        return self.data

    def raise_for_status(self):
        if self.status >= 400:
            raise RuntimeError(f"HTTP {self.status}")


def pexels_photo(i, alt=""):
    return {
        "src": {"large2x": f"https://pexels/{i}.jpg"},
        "alt": alt,
        "photographer": f"Ann {i}",
        "url": f"https://pexels.com/photo/{i}",
    }


class FakeHTTP:
    def __init__(self, cloudinary_pages=None, pexels=None, fail=()):
        self.cloudinary_pages = list(cloudinary_pages or [])
        self.pexels = pexels or {}
        self.fail = set(fail)
        self.calls = []

    def post(self, url, **kw):
        self.calls.append(("post", url, kw))
        if "cloudinary" in self.fail:
            raise RuntimeError("cloudinary down")
        return Resp({"resources": self.cloudinary_pages.pop(0) if self.cloudinary_pages else []})

    def get(self, url, **kw):
        self.calls.append(("get", url, kw))
        if "pexels" in self.fail:
            return Resp({}, status=500)
        return Resp({"photos": self.pexels.get(kw["params"]["query"], [])})


@pytest.fixture
def all_keys(monkeypatch):
    monkeypatch.setenv("PEXELS_API_KEY", "px")
    monkeypatch.setenv("CLOUDINARY_CLOUD_NAME", "demo")
    monkeypatch.setenv("CLOUDINARY_API_KEY", "k")
    monkeypatch.setenv("CLOUDINARY_API_SECRET", "s")


def test_no_providers_configured_returns_nothing(site, credentials):
    http = FakeHTTP()
    assert ImageSourcer(site, credentials, http=http).find(["coffee"], "alt", 3) == []
    assert http.calls == []


def test_pexels_query_suffix_mapping_and_credit(site, credentials, monkeypatch):
    monkeypatch.setenv("PEXELS_API_KEY", "px")
    site["images"]["providers"] = ["pexels"]
    http = FakeHTTP(pexels={"espresso coffee": [pexels_photo(1, "A cup"), pexels_photo(2)]})
    images = ImageSourcer(site, credentials, http=http).find(["espresso"], "fallback alt", 2)

    assert [i["url"] for i in images] == ["https://pexels/1.jpg", "https://pexels/2.jpg"]
    assert images[0]["alt"] == "A cup" and images[1]["alt"] == "espresso"  # falls back to the search term
    assert images[0]["credit"] == "Photo by Ann 1 on Pexels" and images[0]["source"] == "pexels"
    (call,) = http.calls
    assert call[2]["headers"] == {"Authorization": "px"} and call[2]["params"]["orientation"] == "landscape"


def test_cloudinary_first_then_pexels_fills_the_rest(site, credentials, all_keys):
    site["images"]["cloudinary_tag"] = "blog"
    resources = [{"public_id": "a", "secure_url": "https://res/a.jpg", "context": {"custom": {"alt": "Our roastery"}}}]
    http = FakeHTTP(cloudinary_pages=[resources], pexels={"grinder coffee": [pexels_photo(1), pexels_photo(2)]})
    images = ImageSourcer(site, credentials, http=http).find(["grinder"], "fallback", 3)

    assert [i["source"] for i in images] == ["cloudinary", "pexels", "pexels"]
    assert images[0] == {"url": "https://res/a.jpg", "alt": "Our roastery", "credit": "", "credit_url": "", "source": "cloudinary"}
    search = http.calls[0][2]
    assert 'tags="blog"' in search["json"]["expression"] and 'tags:"grinder"' in search["json"]["expression"]
    assert search["auth"] == ("k", "s")


def test_cloudinary_falls_back_to_unfiltered_search(site, credentials, all_keys):
    site["images"]["providers"] = ["cloudinary"]
    http = FakeHTTP(cloudinary_pages=[[], [{"public_id": "folder/b"}]])
    (image,) = ImageSourcer(site, credentials, http=http).find(["latte art"], "Latte", 1)
    assert image["url"] == "https://res.cloudinary.com/demo/image/upload/folder/b"
    assert image["alt"] == "Latte"
    first, second = (c[2]["json"]["expression"] for c in http.calls)
    assert "latte art" in first and "latte art" not in second


def test_failing_provider_is_skipped(site, credentials, all_keys):
    http = FakeHTTP(fail={"cloudinary"}, pexels={"beans coffee": [pexels_photo(9)]})
    images = ImageSourcer(site, credentials, http=http).find(["beans"], "alt", 3)
    assert [i["source"] for i in images] == ["pexels"]


def test_duplicates_removed_and_limit_respected(site, credentials, monkeypatch):
    monkeypatch.setenv("PEXELS_API_KEY", "px")
    site["images"]["providers"] = ["pexels"]
    same = pexels_photo(1)
    http = FakeHTTP(pexels={"a coffee": [same, pexels_photo(2)], "b coffee": [same, pexels_photo(3)]})
    images = ImageSourcer(site, credentials, http=http).find(["a", "b"], "alt", 3)
    urls = [i["url"] for i in images]
    assert len(urls) == len(set(urls)) <= 3


def test_empty_search_terms_use_title(site, credentials, monkeypatch):
    monkeypatch.setenv("PEXELS_API_KEY", "px")
    site["images"]["providers"] = ["pexels"]
    http = FakeHTTP()
    ImageSourcer(site, credentials, http=http).find(["  "], "Article title", 2)
    assert http.calls[0][2]["params"]["query"] == "Article title coffee"
