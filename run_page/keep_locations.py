"""Resolve Keep treadmill locations without manufacturing a GPS route."""

import ast
from datetime import datetime, timedelta


def region(activity):
    try:
        data = ast.literal_eval(activity.get("location_country") or "{}")
    except (ValueError, SyntaxError):
        return {}
    if not isinstance(data, dict) or not data.get("city"):
        return {}
    return {key: data.get(key) for key in ("country", "province", "city")}


def assign_treadmill_cities(activities):
    """Use only nearby, bracketing outdoor runs. Preserve source data in SQLite."""
    previous = None
    pending = []
    for activity in activities:  # Generator.load returns chronological order
        if (
            activity["type"] == "VirtualRun"
            and activity["name"] == "VirtualRun from keep"
        ):
            activity["summary_polyline"] = None
            activity["subtype"] = "treadmill"
            pending.append(activity)
            continue
        if activity["type"] != "Run" or not activity.get("summary_polyline"):
            continue
        if previous and pending:
            before = datetime.fromisoformat(previous["start_date_local"])
            after = datetime.fromisoformat(activity["start_date_local"])
            place = region(previous)
            if place and place == region(activity):
                for run in pending:
                    when = datetime.fromisoformat(run["start_date_local"])
                    if max(when - before, after - when) <= timedelta(hours=48):
                        run["location_country"] = str({**place, "inferred": True})
        previous = activity
        pending.clear()
