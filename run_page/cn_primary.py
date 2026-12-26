"""Build the running website from Garmin CN. Never upload to another account."""

import json
import os
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree

import polyline
from polyline_processor import filter_out
from keep_locations import assign_treadmill_cities

RUNS = {
    "running",
    "track_running",
    "treadmill_running",
    "trail_running",
    "indoor_running",
    "ultra_run",
}
# The two sessions in this FIT were checked separately. Do not count the parent.
LEGS = {585811886: ("2026-04-19 07:33:40", "2026-04-19 07:57:11")}
DB = Path("run_page/data.db")
OUTPUT = Path("src/static/activities.json")


def index(rows):
    out = {}
    for x in rows:
        i = int(x["activityId"])
        if not i or i in out:
            raise ValueError("Repeated ID or unstable inventory")
        out[i] = x
    if not out:
        raise ValueError("Empty inventory")
    return out


def plan(rows):
    planned = {}
    for i, x in index(rows).items():
        kind = x["activityType"]["typeKey"]
        if kind == "multi_sport":
            if i not in LEGS:
                raise ValueError("Review new multisport sessions before publishing")
            for n, t in enumerate(LEGS[i], 1):
                if t in planned:
                    raise ValueError("Duplicate leg")
                planned[t] = (-(i * 100 + n), None)
        elif kind in RUNS:
            t = x["startTimeLocal"]
            if t in planned or x["distance"] <= 0 or x["duration"] <= 0:
                raise ValueError("Conflicting or invalid run")
            planned[t] = (i, x)
    if len({v[0] for v in planned.values()}) != len(planned) or not planned:
        raise ValueError("Invalid run inventory")
    return planned


def generate(rows, download):
    source = plan(rows)
    with sqlite3.connect(DB) as db:
        db.row_factory = sqlite3.Row
        old = {
            r["start_date_local"]: dict(r)
            for r in db.execute("SELECT * FROM activities")
        }
        if (
            len(old) != db.execute("SELECT count(*) FROM activities").fetchone()[0]
            or old.keys() - source.keys()
        ):
            raise ValueError("Missing or ambiguous source activities")
        data = []
        for t, (i, x) in sorted(source.items()):
            r = old.get(t, {})
            if r and r["run_id"] != i and abs(r["run_id"]) < 2**53:
                raise ValueError("Source ID changed")
            if x is None:
                if not r:
                    raise ValueError("Missing multisport leg")
                r.update(run_id=i, name="")
            else:
                indoor = x["activityType"]["typeKey"] in {
                    "treadmill_running",
                    "indoor_running",
                }
                if not r:
                    route = None
                    if not indoor:
                        pts = ElementTree.fromstring(download(i)).findall(".//{*}trkpt")
                        if not pts:
                            raise ValueError("Missing track")
                        route = filter_out(
                            polyline.encode(
                                [
                                    (float(p.get("lat")), float(p.get("lon")))
                                    for p in pts
                                ]
                            )
                        )
                        if not route:
                            raise ValueError("Empty privacy-filtered route")
                    r.update(
                        summary_polyline=route,
                        location_country=str({"city": x.get("locationName") or ""}),
                    )
                duration = max(1, round(x["duration"]))
                elapsed = round(x.get("elapsedDuration") or duration)
                # Imported summaries can include timer seconds outside GPS sampling.
                # For the May 5 track session the FIT samples end before the next run.
                if i == 591383805 and elapsed < duration:
                    duration = elapsed
                elapsed = max(duration, elapsed)

                def interval(sec):
                    return (datetime(1970, 1, 1) + timedelta(seconds=sec)).strftime(
                        "%Y-%m-%d %H:%M:%S.%f"
                    )

                r.update(
                    run_id=i,
                    name="",
                    distance=x["distance"],
                    moving_time=interval(duration),
                    elapsed_time=interval(elapsed),
                    type="VirtualRun" if indoor else "Run",
                    subtype="treadmill" if indoor else "Run",
                    start_date=x["startTimeGMT"],
                    start_date_local=t,
                    average_heartrate=x.get("averageHR"),
                    average_speed=x["distance"] / duration,
                    elevation_gain=x.get("elevationGain"),
                )
                if indoor:
                    r["summary_polyline"] = None
            data.append(r)

        db.execute("CREATE TEMP TABLE staged AS SELECT * FROM activities WHERE 0")
        cols = [x[1] for x in db.execute("PRAGMA table_info(activities)")]
        db.executemany(
            "INSERT INTO staged VALUES (" + ",".join(":" + c for c in cols) + ")", data
        )
        db.execute(
            "DELETE FROM activities WHERE run_id NOT IN (SELECT run_id FROM staged)"
        )
        db.execute("INSERT OR REPLACE INTO activities SELECT * FROM staged")
        from generator import Generator

        db.commit()
    exported = Generator(str(DB)).load()
    for r in exported:
        if r["type"] == "VirtualRun":
            r["name"] = "VirtualRun from keep"
    assign_treadmill_cities(exported)
    for r in exported:
        r["name"] = ""
    if len(exported) != len(source):
        raise ValueError("Export lost an activity")
    OUTPUT.write_text(json.dumps(exported))
    print("Published runs", len(exported))


def client(domain, secret):
    import garth
    import requests

    auth = garth.Client()
    auth.configure(domain=domain, timeout=30)
    auth.loads(os.environ[secret])
    if auth.domain != domain:
        raise ValueError("Wrong region")
    if auth.oauth2_token.expired:
        auth.refresh_oauth2()

    def get(path, files=None):
        if files and (domain != "garmin.com" or path != "upload-service/upload/"):
            raise ValueError("Invalid destination")
        resp = requests.request(
            "POST" if files else "GET",
            "https://connectapi." + domain + "/" + path,
            headers={"Authorization": str(auth.oauth2_token), "nk": "NT"},
            files=files,
            allow_redirects=False,
            timeout=45,
        )
        resp.raise_for_status()
        return resp

    return get


def inventory(get):
    rows = []
    for start in range(0, 10000, 100):
        page = get(
            f"activitylist-service/activities/search/activities?start={start}&limit=100"
        ).json()
        if not isinstance(page, list):
            raise ValueError("Invalid response")
        if not page:
            index(rows)
            return rows
        rows.extend(page)
    raise ValueError("Incomplete inventory")


if __name__ == "__main__":
    get = client("garmin.cn", "GARMIN_CN")
    generate(
        inventory(get),
        lambda i: get(f"download-service/export/gpx/activity/{i}").content,
    )
