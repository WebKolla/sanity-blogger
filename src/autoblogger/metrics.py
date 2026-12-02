"""CloudWatch metrics, buffered and flushed in a single call per run.

Dimensions are deliberately low-cardinality (never a workflow id), so the
number of custom metrics - and their cost - stays constant over time.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

# USD per million tokens (input, output) at Anthropic list prices. Bedrock and
# regional endpoints can differ, so treat the resulting figure as an estimate.
# Longest prefix wins, so more specific ids must not be shadowed by shorter ones.
PRICING_PER_MTOK = {
    "claude-fable-5-2": (8.00, 40.00),
    "claude-fable-5": (10.00, 50.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-opus-5": (5.00, 25.00),
    "claude-opus-4": (5.00, 25.00),
    "claude-sonnet-5": (2.00, 10.00),
    "claude-sonnet-4": (3.00, 15.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-haiku-4-5": (1.00, 5.00),
}


def estimate_cost_usd(model_id: str, input_tokens: int, output_tokens: int) -> float:
    model = model_id.split("anthropic.", 1)[-1]
    match = max((k for k in PRICING_PER_MTOK if model.startswith(k)), key=len, default=None)
    if match is None:
        return 0.0
    price_in, price_out = PRICING_PER_MTOK[match]
    return (input_tokens * price_in + output_tokens * price_out) / 1_000_000


class Metrics:
    def __init__(self, namespace: str, region: str, enabled: bool = True, client: Any = None):
        self.namespace = namespace
        self.region = region
        self.enabled = enabled
        self._client = client
        self._data: list[dict] = []
        self.totals = {"input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}

    def put(self, name: str, value: float, unit: str = "None", **dimensions: str) -> None:
        self._data.append(
            {
                "MetricName": name,
                "Value": float(value),
                "Unit": unit,
                "Timestamp": datetime.now(UTC),
                "Dimensions": [{"Name": k, "Value": str(v)} for k, v in dimensions.items()],
            }
        )

    def record_llm_usage(self, agent: str, model_id: str, input_tokens: int, output_tokens: int) -> float:
        cost = estimate_cost_usd(model_id, input_tokens, output_tokens)
        self.totals["input_tokens"] += input_tokens
        self.totals["output_tokens"] += output_tokens
        self.totals["cost_usd"] += cost
        self.put("InputTokens", input_tokens, "Count", Agent=agent)
        self.put("OutputTokens", output_tokens, "Count", Agent=agent)
        self.put("EstimatedCostUSD", cost, "None", Agent=agent)
        return cost

    def flush(self) -> None:
        if not self.enabled or not self._data:
            self._data.clear()
            return
        try:
            client = self._client
            if client is None:
                import boto3

                client = boto3.client("cloudwatch", region_name=self.region)
            for i in range(0, len(self._data), 500):  # API limit is 1000 per call
                client.put_metric_data(Namespace=self.namespace, MetricData=self._data[i : i + 500])
        except Exception as exc:  # metrics must never fail a run
            print(f'{{"level":"WARNING","message":"metrics flush failed: {exc}"}}')
        finally:
            self._data.clear()
