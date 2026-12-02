"""DynamoDB workflow store.

Table layout (created by template.yaml):

* partition key ``workflow_id``
* GSI ``status-created_at-index`` (``status`` + ``created_at``) so "recent
  published articles" is a Query instead of a full-table Scan
* TTL attribute ``expires_at``: unpublished workflows expire automatically,
  published ones keep their record (used for de-duplication)
"""

from __future__ import annotations

import time
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

STATUS_INDEX = "status-created_at-index"


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def to_dynamo(value: Any) -> Any:
    """Convert floats to Decimal (DynamoDB rejects Python floats)."""
    if isinstance(value, float):
        return Decimal(str(value))
    if isinstance(value, dict):
        return {k: to_dynamo(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_dynamo(v) for v in value]
    return value


def from_dynamo(value: Any) -> Any:
    """Convert Decimals back to int/float so values are JSON serialisable."""
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    if isinstance(value, dict):
        return {k: from_dynamo(v) for k, v in value.items()}
    if isinstance(value, list):
        return [from_dynamo(v) for v in value]
    return value


class ConflictError(RuntimeError):
    """Raised when a conditional state transition loses a race."""


class WorkflowStore:
    def __init__(self, table_name: str, region: str, ttl_days: int = 30, table: Any = None):
        if table is None:
            import boto3

            table = boto3.resource("dynamodb", region_name=region).Table(table_name)
        self.table = table
        self.ttl_days = ttl_days

    # -- writes -----------------------------------------------------------

    def create(self, workflow_id: str, trigger: str) -> None:
        ts = now_iso()
        self.table.put_item(
            Item={
                "workflow_id": workflow_id,
                "status": "initialized",
                "trigger": trigger,
                "created_at": ts,
                "updated_at": ts,
                "agent_states": {},
                "expires_at": int(time.time()) + self.ttl_days * 86400,
                "schema_version": 3,
            },
            ConditionExpression="attribute_not_exists(workflow_id)",
        )

    def update(self, workflow_id: str, status: str | None = None, remove: tuple[str, ...] = (), **fields: Any) -> None:
        values = dict(fields)
        if status is not None:
            values["status"] = status
        values["updated_at"] = now_iso()
        names = {f"#{k}": k for k in values}
        expr = "SET " + ", ".join(f"#{k} = :{k}" for k in values)
        if remove:
            names.update({f"#{k}": k for k in remove})
            expr += " REMOVE " + ", ".join(f"#{k}" for k in remove)
        self.table.update_item(
            Key={"workflow_id": workflow_id},
            UpdateExpression=expr,
            ExpressionAttributeNames=names,
            ExpressionAttributeValues={f":{k}": to_dynamo(v) for k, v in values.items()},
        )

    def set_agent_state(self, workflow_id: str, agent: str, state: dict) -> None:
        self.table.update_item(
            Key={"workflow_id": workflow_id},
            UpdateExpression="SET agent_states.#a = :s, updated_at = :u",
            ExpressionAttributeNames={"#a": agent},
            ExpressionAttributeValues={":s": to_dynamo(state), ":u": now_iso()},
        )

    def transition(
        self,
        workflow_id: str,
        expected: str,
        new: str,
        stale_status: str | None = None,
        stale_after_seconds: int = 0,
        **fields: Any,
    ) -> None:
        """Atomically move ``expected`` -> ``new``; raise ConflictError otherwise.

        If ``stale_status`` is given, a workflow stuck in that status for longer than
        ``stale_after_seconds`` may also be taken over (e.g. a timed-out publish).
        """
        from botocore.exceptions import ClientError

        values = {**fields, "status": new, "updated_at": now_iso()}
        names = {f"#{k}": k for k in values}
        condition_values = {":expected": expected}
        condition = "#status = :expected"
        if stale_status:
            cutoff = datetime.fromtimestamp(time.time() - stale_after_seconds, UTC).isoformat()
            condition += " OR (#status = :stale AND #updated_at < :cutoff)"
            condition_values.update({":stale": stale_status, ":cutoff": cutoff})
        try:
            self.table.update_item(
                Key={"workflow_id": workflow_id},
                UpdateExpression="SET " + ", ".join(f"#{k} = :{k}" for k in values),
                ConditionExpression=condition,
                ExpressionAttributeNames=names,
                ExpressionAttributeValues={
                    **{f":{k}": to_dynamo(v) for k, v in values.items()},
                    **condition_values,
                },
            )
        except ClientError as exc:
            if exc.response["Error"]["Code"] == "ConditionalCheckFailedException":
                raise ConflictError(f"workflow {workflow_id} is not in status {expected!r}") from exc
            raise

    # -- reads ------------------------------------------------------------

    def get(self, workflow_id: str) -> dict | None:
        item = self.table.get_item(Key={"workflow_id": workflow_id}, ConsistentRead=True).get("Item")
        return from_dynamo(item) if item else None

    def recent(self, status: str, limit: int | None = 20, include_body: bool = False) -> list[dict]:
        """Most recent workflows with ``status`` (newest first), via the GSI.

        ``limit=None`` pages through every matching item.
        """
        from boto3.dynamodb.conditions import Key

        projection = ["workflow_id", "created_at", "topic", "article_title"]
        if include_body:
            projection.append("article")
        kwargs: dict[str, Any] = {
            "IndexName": STATUS_INDEX,
            "KeyConditionExpression": Key("status").eq(status),
            "ScanIndexForward": False,
            "ProjectionExpression": ", ".join(f"#{p}" for p in projection),
            "ExpressionAttributeNames": {f"#{p}": p for p in projection},
        }
        items: list[dict] = []
        while True:
            if limit is not None:
                kwargs["Limit"] = limit - len(items)
            response = self.table.query(**kwargs)
            items.extend(from_dynamo(i) for i in response.get("Items", []))
            if "LastEvaluatedKey" not in response or (limit is not None and len(items) >= limit):
                return items
            kwargs["ExclusiveStartKey"] = response["LastEvaluatedKey"]
