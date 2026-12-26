"""Manual inventory only. Never print provider responses or individual activities."""

import json
import logging
import os
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path


def timestamp(value):
    dt = datetime.fromisoformat(value)
    if not dt.tzinfo:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.timestamp()


def pages(fetch, key):
    seen = set()
    for page in range(100):
        batch = fetch(page)
        if not isinstance(batch, list):
            raise ValueError("Unexpected response")
        if not batch:
            return
        for row in batch:
            if not row[key] or row[key] in seen:
                raise ValueError("Unstable pagination")
            seen.add(row[key])
            yield row
    raise ValueError("Incomplete inventory")


def garmin(domain, secret):
    import garth
    import requests

    client = garth.Client()
    client.configure(domain=domain, timeout=30)
    client.loads(os.environ[secret])
    if client.domain != domain:
        raise ValueError("Unexpected region")
    if client.oauth2_token.expired:
        client.refresh_oauth2()

    def fetch(page):
        response = requests.get(
            f"https://connectapi.{domain}/activitylist-service/activities/search/activities",
            params={"start": page * 100, "limit": 100},
            headers={"Authorization": str(client.oauth2_token), "nk": "NT"},
            timeout=35,
        )
        response.raise_for_status()
        return response.json()

    return [
        (
            timestamp(a["startTimeGMT"]),
            float(a.get("elapsedDuration") or a.get("duration") or 0),
            float(a.get("distance") or 0),
        )
        for a in pages(fetch, "activityId")
    ]


def strava():
    import requests

    # Authentication only. All activity requests are GETs.
    auth = requests.post(
        "https://www.strava.com/oauth/token",
        data={
            "client_id": os.environ["STRAVA_ID"],
            "client_secret": os.environ["STRAVA_SECRET"],
            "refresh_token": os.environ["STRAVA_REFRESH"],
            "grant_type": "refresh_token",
        },
        timeout=30,
        allow_redirects=False,
    )
    auth.raise_for_status()
    token = auth.json()["access_token"]

    def fetch(page):
        response = requests.get(
            "https://www.strava.com/api/v3/athlete/activities",
            params={"page": page + 1, "per_page": 200},
            headers={"Authorization": f"Bearer {token}"},
            timeout=30,
        )
        response.raise_for_status()
        return response.json()

    return [
        (timestamp(a["start_date"]), float(a["elapsed_time"]), float(a["distance"]))
        for a in pages(fetch, "id")
    ]


def classify(activity, inventory):
    start = timestamp(activity["start_date"])
    h, m, s = map(int, activity["moving_time"].split(":"))
    duration = h * 3600 + m * 60 + s
    distance = activity["distance"]
    review = False
    for other, elapsed, metres in inventory:
        delta = abs(other - start)
        similar = abs(distance - metres) <= max(50, distance * 0.03)
        if delta <= 5 and similar:
            return "matched"
        # Includes separate legs of a single multisport session and timezone drift.
        if (
            delta <= 300
            or (other < start + duration and start < other + elapsed)
            or (
                delta <= 86400
                and similar
                and abs(duration - elapsed) <= max(60, duration * 0.1)
            )
        ):
            review = True
    return "review" if review else "unmatched"


def main():
    logging.disable(logging.CRITICAL)
    source = json.loads(Path("src/static/activities.json").read_text())
    if not source or len({a["run_id"] for a in source}) != len(source):
        raise ValueError("Invalid source inventory")
    print("Website records:", len(source))
    results = {}
    for name, read in [
        ("CN", lambda: garmin("garmin.cn", "GARMIN_CN")),
        ("Global", lambda: garmin("garmin.com", "GARMIN_GLOBAL")),
        ("Strava", strava),
    ]:
        try:
            inventory = read()
            if not inventory:
                raise ValueError("Empty inventory")
            results[name] = [classify(a, inventory) for a in source]
            print(
                name,
                "visible:",
                len(inventory),
                "website comparison:",
                dict(Counter(results[name])),
            )
        except Exception as exc:
            status = getattr(getattr(exc, "response", None), "status_code", None)
            print(name, "incomplete:", type(exc).__name__, status or "")
    if len(results) != 3:
        raise SystemExit("Incomplete audit. Do not import.")
    groups = Counter()
    for cn, global_, st in zip(results["CN"], results["Global"], results["Strava"]):
        if cn != "unmatched":
            continue
        groups[(global_, st)] += 1
    print("CN unmatched by (Global, Strava) status:", dict(groups))
    print("Visible activities only. No automatic import clearance.")


if __name__ == "__main__":
    main()
