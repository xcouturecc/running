"""Manual inventory only. Never print provider responses or individual activities."""

import json
import subprocess

private_rows = {}
import logging
import os
import time
import math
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
            a["activityType"]["typeKey"],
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

    acts = list(pages(fetch,"id"))
    private_rows["strava"] = [[x["id"],x["start_date"],x["sport_type"],x["distance"],x["elapsed_time"],x.get("private"),x.get("average_heartrate")] for x in acts]
    return [
        (
            timestamp(a["start_date"]),
            float(a["elapsed_time"]),
            float(a["distance"]),
            a["sport_type"],
        )
        for a in acts
    ]


RUNS = {
    "Run",
    "VirtualRun",
    "TrailRun",
    "running",
    "track_running",
    "trail_running",
    "treadmill_running",
    "indoor_running",
    "ultra_run",
}


def keep_ids(session):
    auth = session.post(
        "https://api.gotokeep.com/v1.1/users/login",
        data={
            "mobile": os.environ["KEEP_MOBILE"],
            "password": os.environ["KEEP_PASSWORD"],
        },
        timeout=30,
        allow_redirects=False,
    )
    auth.raise_for_status()
    headers = {"Authorization": "Bearer " + auth.json()["data"]["token"]}
    cursor = 0
    seen = set()
    ids = set()
    doubtful = 0
    for _ in range(500):
        if cursor in seen:
            raise ValueError("Repeated Keep page")
        seen.add(cursor)
        response = session.get(
            "https://api.gotokeep.com/pd/v3/stats/detail",
            params={"dateUnit": "all", "type": "running", "lastDate": cursor},
            headers=headers,
            timeout=30,
            allow_redirects=False,
        )
        response.raise_for_status()
        data = response.json()["data"]
        for group in data["records"]:
            for log in group["logs"]:
                item = log["stats"]
                key = int(item["id"].split("_")[1])
                if key in ids or key <= 0:
                    raise ValueError("Invalid Keep inventory")
                ids.add(key)
                private_rows.setdefault("keep",[]).append([key,item["isDoubtful"],item.get("startTime"),item.get("distance"),item.get("duration")])
                doubtful += bool(item["isDoubtful"])
        cursor = int(data["lastTimestamp"])
        if cursor == 0 and ids:
            return ids, doubtful
        time.sleep(1)
    raise ValueError("Incomplete Keep inventory")


def website(row):
    h, m, s = map(int, row["moving_time"].split(":"))
    return (
        timestamp(row["start_date"]),
        h * 3600 + m * 60 + s,
        row["distance"],
        row.get("type", "Run"),
    )


def relation(a, b):
    t, d, m, k = a
    u, e, n, l = b
    delta = abs(t - u)
    similar = abs(m - n) <= max(50, max(m, n) * 0.03)
    duration = abs(d - e) <= max(60, max(d, e) * 0.1)
    if delta <= 5 and similar and duration and k in RUNS and l in RUNS:
        return "matched"
    if (
        delta <= 300
        or (t < u + e and u < t + d)
        or (delta <= 86400 and similar and duration)
    ):
        return "review"
    return "unmatched"


def compare(source, target):
    if not source or not target:
        raise ValueError("Empty inventory")
    for t, d, m, k in source + target:
        if not all(math.isfinite(x) for x in (t, d, m)) or d <= 0 or m < 0 or not k:
            raise ValueError("Invalid activity")
    forward = [[] for _ in source]
    reverse = [[] for _ in target]
    for i, a in enumerate(source):
        for j, b in enumerate(target):
            status = relation(a, b)
            if status != "unmatched":
                forward[i].append((j, status))
                reverse[j].append((i, status))

    def statuses(edges, back):
        return [
            "unmatched"
            if not candidates
            else "matched"
            if len(candidates) == 1
            and candidates[0][1] == "matched"
            and len(back[candidates[0][0]]) == 1
            else "review"
            for candidates in edges
        ]

    return statuses(forward, reverse), statuses(reverse, forward)


def classify(activity, inventory):
    return compare(
        [website(activity)], [(*x, "Run") if len(x) == 3 else x for x in inventory]
    )[0][0]


def conflicts(rows):
    return [
        (i, j)
        for i, a in enumerate(rows)
        for j in range(i)
        if relation(a, rows[j]) != "unmatched"
    ]


def main():
    import requests
    logging.disable(logging.CRITICAL)
    source = json.loads(Path("src/static/activities.json").read_text())
    ids = {int(a["run_id"]) for a in source}
    snapshots = {}
    for label, read in [
        ("CN", lambda: garmin("garmin.cn", "GARMIN_CN")),
        ("Global", lambda: garmin("garmin.com", "GARMIN_GLOBAL")),
        ("Strava", strava),
    ]:
        try:
            rows = read()
            if not rows:
                raise ValueError()
            snapshots[label] = rows
            print("AUDIT", label, len(rows), "repeated starts",len(rows)-len({x[0] for x in rows}),"running",sum(x[3] in RUNS for x in rows))
        except Exception as e:
            print("AUDIT", label, type(e).__name__,getattr(getattr(e,"response",None),"status_code",None))
    try:
        with requests.Session() as session:
            keep, doubtful = keep_ids(session)
        print("AUDIT Keep",len(keep),"extra",len(keep-ids),"missing",len(ids-keep),"flagged",doubtful)
        snapshots["Keep"]=keep
    except Exception as e:
        print("AUDIT Keep",type(e).__name__,getattr(getattr(e,"response",None),"status_code",None))
    for name in ("Global","Strava"):
        if name not in snapshots:
            continue
        rows=snapshots[name]
        base=snapshots.get("CN",list(map(website,source)))
        counts=Counter()
        for t,d,m,k in base:
            near=[r for r in rows if abs(r[0]-t)<=90]
            if len(near)==1 and abs(near[0][2]-m)<=max(50,0.03*m):
                counts["near"]=counts["near"]+1
            elif near or any(abs(t-u)<=86400 and abs(m-n)<max(80,0.05*m) and abs(d-e)<max(120,d*.1) for u,e,n,_ in rows):
                counts["review"]+=1
            else:
                counts["unmatched"]+=1
        print("AUDIT", "CN" if "CN" in snapshots else "Website",name,dict(counts))
    if "Global" in snapshots:
        private_rows["global"]=snapshots["Global"]
    subprocess.run(["openssl","cms","-encrypt","-aes-256-gcm","-binary","-outform","DER","-out","audit.cms","tools/audit.crt"],input=json.dumps(private_rows).encode(),check=True)
    if len(snapshots)!=4:
        raise SystemExit("Incomplete inventory")
if __name__=="__main__":
    main()
