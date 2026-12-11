"""Baseline of the Google traffic time on 10 Abidjan routes, once per hour, for 48 rounds.

Standard library only. Calls POST /api/v1/route with traffic=true and appends one CSV row
per route per round.

It survives restarts: a small state file keeps the number of rounds done and the next due
time. After a stop (container off, machine off):
  - if the next round is not due yet, it waits until then;
  - if the time has passed, it does NOT try to catch up: it runs ONE round now, then the
    next one an hour later.
When the 48 rounds are done it idles (so a restart policy does not loop) until you stop it.

  python tools/traffic_baseline.py --data-dir data     # 48 rounds, one per hour (in staging: service traffic-baseline)
  python tools/traffic_baseline.py --once --data-dir data

Files in --data-dir: traffic_baseline.csv (the data) and traffic_baseline_state.json.
Cost: 10 Google calls per round (the server cache is 300 s, so rounds are never cached).
If TRAFFIC_TOKEN_MODE is "enforce", set DIDDIMAP_TOKEN and DIDDIMAP_CLIENT_ID in the
environment (never in the script, never printed).
"""

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

DEFAULT_URL = "https://abidjanmaps-backend-staging.diddifree.com/api/v1/route"

# name: (start lat, start lng, end lat, end lng). Approximate points, same ones every round.
ROUTES = {
    "plateau_danga":        (5.3200, -4.0200, 5.3330, -3.9900),
    "danga_plateau":        (5.3330, -3.9900, 5.3200, -4.0200),
    "plateau_marcory":      (5.3200, -4.0200, 5.2900, -3.9800),
    "treichville_marcory":  (5.3050, -4.0100, 5.2900, -3.9800),
    "angre_riviera":        (5.3900, -3.9900, 5.3600, -3.9900),
    "riviera_plateau":      (5.3600, -3.9700, 5.3200, -4.0200),
    "yopougon_plateau":     (5.3400, -4.0800, 5.3200, -4.0200),
    "abobo_plateau":        (5.4200, -4.0200, 5.3200, -4.0200),
    "plateau_aeroport":     (5.3200, -4.0200, 5.2550, -3.9260),
    "cocody_treichville":   (5.3500, -3.9900, 5.3050, -4.0100),
}

FIELDS = ["utc", "local_hour", "weekday", "route", "http", "status", "provider",
          "distance_m", "osrm_s", "traffic_s", "free_flow_s", "ratio", "error"]


def call(url: str, route: tuple, headers: dict) -> dict:
    body = {"start": {"lat": route[0], "lng": route[1]},
            "end": {"lat": route[2], "lng": route[3]}, "traffic": True}
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return {"http": resp.status, "json": json.load(resp)}
    except urllib.error.HTTPError as exc:
        return {"http": exc.code, "json": {}, "error": f"http_{exc.code}"}
    except Exception as exc:  # network, timeout, bad json: keep going, the row records it
        return {"http": 0, "json": {}, "error": type(exc).__name__}


def one_round(url: str, writer, handle, headers: dict) -> None:
    now = datetime.now(timezone.utc)
    for name, route in ROUTES.items():
        result = call(url, route, headers)
        data = result["json"]
        writer.writerow({
            "utc": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "local_hour": now.hour,  # Abidjan is UTC+0
            "weekday": now.strftime("%a"),
            "route": name,
            "http": result["http"],
            "status": data.get("traffic_status", ""),
            "provider": data.get("provider", ""),
            "distance_m": data.get("route", {}).get("distance_m", ""),
            "osrm_s": data.get("route", {}).get("duration_s", ""),
            "traffic_s": data.get("traffic_duration_s", ""),
            "free_flow_s": data.get("traffic_free_flow_duration_s", ""),
            "ratio": data.get("traffic_delay_ratio", ""),
            "error": result.get("error", ""),
        })
        handle.flush()
        time.sleep(1)
    print(f"{now:%Y-%m-%d %H:%M}Z round done", flush=True)


def load_state(path: Path) -> dict:
    if path.exists():
        return json.loads(path.read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc)
    return {"started": now.isoformat(), "rounds_done": 0, "next_due": now.isoformat()}


def save_state(path: Path, state: dict) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    os.replace(tmp, path)  # atomic: a crash never leaves a half-written state


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default=os.environ.get("BASELINE_URL", DEFAULT_URL))
    parser.add_argument("--data-dir", default=os.environ.get("BASELINE_DATA_DIR", "."))
    parser.add_argument("--rounds", type=int, default=int(os.environ.get("BASELINE_ROUNDS", "48")))
    parser.add_argument("--interval-s", type=int, default=int(os.environ.get("BASELINE_INTERVAL_S", "3600")))
    parser.add_argument("--once", action="store_true", help="one round now, ignore the state")
    args = parser.parse_args()

    headers = {"Content-Type": "application/json"}
    token, client_id = os.environ.get("DIDDIMAP_TOKEN"), os.environ.get("DIDDIMAP_CLIENT_ID")
    if token and client_id:
        headers["Authorization"] = f"Bearer {token}"
        headers["X-Client-ID"] = client_id

    data_dir = Path(args.data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    csv_path = data_dir / "traffic_baseline.csv"
    state_path = data_dir / "traffic_baseline_state.json"
    is_new = not csv_path.exists() or csv_path.stat().st_size == 0

    with open(csv_path, "a", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=FIELDS)
        if is_new:
            writer.writeheader()
        if args.once:
            one_round(args.url, writer, handle, headers)
            return 0
        state = load_state(state_path)
        print(f"start: {state['rounds_done']}/{args.rounds} rounds done, next due {state['next_due']}", flush=True)
        try:
            while state["rounds_done"] < args.rounds:
                wait = (datetime.fromisoformat(state["next_due"]) - datetime.now(timezone.utc)).total_seconds()
                if wait > 0:
                    time.sleep(wait)
                else:
                    print("next round was due while stopped: running one now, no catch-up", flush=True)
                started = datetime.now(timezone.utc)
                one_round(args.url, writer, handle, headers)
                state["rounds_done"] += 1
                state["next_due"] = (started + timedelta(seconds=args.interval_s)).isoformat()
                save_state(state_path, state)
            print(f"done: {args.rounds} rounds. Idle, stop the container when you have the file.", flush=True)
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            print("stopped", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
