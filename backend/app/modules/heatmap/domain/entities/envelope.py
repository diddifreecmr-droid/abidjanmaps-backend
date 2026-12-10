"""Event envelope (standard section 5, rule 11), consumer side."""

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class EventEnvelope:
    event_type: str
    schema_version: int
    aggregate_type: str
    aggregate_id: str
    data: dict[str, Any]
    producer: str
    event_id: str
    occurred_at: str
    extra: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "EventEnvelope":
        """Raises KeyError, TypeError or ValueError when the envelope is malformed."""
        if not isinstance(raw, dict):
            raise TypeError("envelope must be an object")
        data = raw["data"]
        if not isinstance(data, dict):
            raise TypeError("data must be an object")
        return cls(
            event_type=str(raw["event_type"]),
            schema_version=int(raw["schema_version"]),
            aggregate_type=str(raw["aggregate_type"]),
            aggregate_id=str(raw["aggregate_id"]),
            data=data,
            producer=str(raw["producer"]),
            event_id=str(raw["event_id"]),
            occurred_at=str(raw["occurred_at"]),
        )
