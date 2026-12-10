"""Write geo activity batches to a Redis stream, for staging checks before any producer exists (ticket 368).

Usage (from backend/):
    python -m scripts.fake_geo_producer --redis-url redis://diddigo:PASSWORD@redis-cache:6379/0 \\
        --producer diddigo --cell 89283082803ffff --demand 3 --supply 5
    ... --lat 5.3329 --lng -4.02003            (the cell is computed from a point)
    ... --duplicate                             (send the same entry twice: it must count once)
    ... --bad resolution|cell|window|schema     (send an invalid batch: it must be rejected and dead-lettered)

Use the producer's own account for the matching stream (a producer can only XADD its own stream).
The window is the current one, aligned on 60 s. The password is read from the URL: do not paste it in a ticket.
"""

import argparse
import asyncio
import json
import uuid
from datetime import UTC, datetime

import h3
from redis.asyncio import Redis

WINDOW_SECONDS = 60


def window_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    epoch = int(now.timestamp())
    return datetime.fromtimestamp(epoch - epoch % WINDOW_SECONDS, tz=UTC)


def build_envelope(producer: str, cell: str, demand: int, supply: int, *, bad: str | None = None) -> dict:
    start = window_start()
    data = {
        "window_start": start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "window_seconds": WINDOW_SECONDS,
        "resolution": 9,
        "part": 1,
        "parts": 1,
        "items": [
            {"cell": cell, "kind": "demand", "metric": "counter", "subtype": "ride_requested", "count": demand},
            {"cell": cell, "kind": "supply", "metric": "gauge", "subtype": "driver_available", "count": supply},
        ],
    }
    if bad == "resolution":
        data["resolution"] = 8
    elif bad == "cell":
        data["items"][0]["cell"] = "not-a-cell"  # only that item is dropped, the batch is kept
    elif bad == "window":
        data["window_start"] = "2020-01-01T00:00:00Z"
    elif bad == "schema":
        data.pop("items")
    return {
        "event_id": str(uuid.uuid4()),
        "event_type": "geo.activity.batch_reported",
        "schema_version": 1,
        "producer": producer,
        "aggregate_type": "geo_activity",
        "aggregate_id": f"{producer}:{data['window_start']}",
        "occurred_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "request_id": f"fake-producer-{uuid.uuid4().hex[:8]}",
        "data": data,
    }


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    parser.add_argument("--redis-url", required=True)
    parser.add_argument("--producer", required=True, choices=["diddigo", "diddisend", "diddifood"])
    parser.add_argument("--cell", help="H3 res-9 cell")
    parser.add_argument("--lat", type=float)
    parser.add_argument("--lng", type=float)
    parser.add_argument("--demand", type=int, default=3)
    parser.add_argument("--supply", type=int, default=5)
    parser.add_argument("--duplicate", action="store_true")
    parser.add_argument("--bad", choices=["resolution", "cell", "window", "schema"])
    args = parser.parse_args()
    cell = args.cell
    if cell is None:
        if args.lat is None or args.lng is None:
            raise SystemExit("give --cell or --lat and --lng")
        cell = h3.latlng_to_cell(args.lat, args.lng, 9)
    envelope = build_envelope(args.producer, cell, args.demand, args.supply, bad=args.bad)
    redis = Redis.from_url(args.redis_url, decode_responses=True)
    try:
        stream = f"{args.producer}.geoactivity.v1"
        payload = {"payload": json.dumps(envelope, separators=(",", ":"))}
        for _ in range(2 if args.duplicate else 1):
            entry_id = await redis.xadd(stream, payload, maxlen=2000, approximate=True)
            print(f"sent {stream} id={entry_id} event_id={envelope['event_id']} cell={cell}")
    finally:
        await redis.aclose()


if __name__ == "__main__":
    asyncio.run(main())
