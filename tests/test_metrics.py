import pytest

from sanity_blogger.metrics import Metrics, estimate_cost_usd


class FakeCloudWatch:
    def __init__(self, fail=False):
        self.calls = []
        self.fail = fail

    def put_metric_data(self, Namespace, MetricData):
        if self.fail:
            raise RuntimeError("throttled")
        self.calls.append((Namespace, list(MetricData)))


def test_flush_batches_into_chunks_and_clears():
    cw = FakeCloudWatch()
    m = Metrics("SanityBlogger", "us-east-1", client=cw)
    for i in range(1_200):
        m.put("X", i)
    m.flush()
    assert [len(batch) for _, batch in cw.calls] == [500, 500, 200]
    assert all(ns == "SanityBlogger" for ns, _ in cw.calls)
    m.flush()  # nothing buffered -> no call
    assert len(cw.calls) == 3


def test_dimensions_are_low_cardinality():
    cw = FakeCloudWatch()
    m = Metrics("ns", "us-east-1", client=cw)
    m.record_llm_usage("writer", "anthropic.claude-sonnet-5-5", 1_000, 1_000)
    m.flush()
    dims = {tuple((d["Name"], d["Value"]) for d in datum["Dimensions"]) for _, batch in cw.calls for datum in batch}
    assert dims == {(("Agent", "writer"),)}


def test_disabled_metrics_never_call_cloudwatch():
    cw = FakeCloudWatch()
    m = Metrics("ns", "us-east-1", enabled=False, client=cw)
    m.put("X", 1)
    m.flush()
    assert cw.calls == [] and m._data == []


def test_flush_errors_are_swallowed():
    m = Metrics("ns", "us-east-1", client=FakeCloudWatch(fail=True))
    m.put("X", 1)
    m.flush()  # must not raise
    assert m._data == []


@pytest.mark.parametrize(
    "model, expected",
    [
        ("anthropic.claude-opus-5-5", 4 + 20),
        ("claude-opus-5", 5 + 25),
        ("claude-fable-5-2", 8 + 40),
        ("claude-fable-5-1", 10 + 50),
        ("anthropic.claude-haiku-5-5", 0.10 + 0.50),
        ("claude-haiku-4-5", 1 + 5),
    ],
)
def test_most_specific_price_wins(model, expected):
    assert estimate_cost_usd(model, 1_000_000, 1_000_000) == pytest.approx(expected)
