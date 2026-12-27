"""Incremental CN-only relay. An uncertain POST must never be replayed."""

import hashlib
import json
import os
import subprocess
import time
from datetime import datetime
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

import requests
from cn_primary import client, index, inventory

STATE = Path("run_page/cn_delivery.json")
CUTOFF = "2026-12-22 10:40:53"


def require(ok):
    if not ok:
        raise ValueError("Delivery requires reconciliation")


def token(key):
    return hashlib.sha256(str(key).encode()).hexdigest()


def persist(state):
    STATE.write_text(json.dumps(state, sort_keys=True, indent=2) + "\n")
    for cmd in (
        ["add", str(STATE)],
        ["commit", "-m", "Record CN delivery checkpoint", "--", str(STATE)],
        ["push", "origin", "HEAD:master"],
    ):
        subprocess.run(["git", *cmd], check=True)


def fields(x):
    stamp = x.get("startTimeGMT") or x["start_date"]
    t = datetime.fromisoformat(stamp.replace("Z", "+00:00")).replace(tzinfo=None)
    return (
        t,
        float(x["distance"]),
        float(
            next(
                x[k]
                for k in ("elapsedDuration", "elapsed_time", "duration")
                if x.get(k) is not None
            )
        ),
    )


def close(x, y):
    t, m, d = fields(x)
    u, n, e = fields(y)
    delta = (t - u).total_seconds()
    return (
        abs(delta) <= 120
        or -d < delta < e
        or (
            abs(delta) < 90000
            and abs(m - n) <= max(50, m * 0.03)
            and abs(d - e) < max(60, d * 0.05)
        )
    )


def original(cn, i):
    with ZipFile(BytesIO(cn(f"download-service/files/activity/{i}").content)) as z:
        (item,) = z.infolist()
        ext = item.filename.split(".")[-1].lower()
        require(item.file_size < 32000000 and ext in {"fit", "tcx", "gpx"})
        return "activity." + ext, z.read(item)


def strava():
    resp = requests.post(
        "https://www.strava.com/oauth/token",
        data={
            "client_id": os.environ["STRAVA_ID"],
            "client_secret": os.environ["STRAVA_SECRET"],
            "refresh_token": os.environ["STRAVA_REFRESH"],
            "grant_type": "refresh_token",
        },
        allow_redirects=False,
        timeout=30,
    )
    resp.raise_for_status()
    headers = {"Authorization": "Bearer " + resp.json()["access_token"]}

    def api(path, **kw):
        r = requests.request(
            "POST" if "files" in kw else "GET",
            "https://www.strava.com/api/v3/" + path,
            headers=headers,
            timeout=45,
            allow_redirects=False,
            **kw,
        )
        r.raise_for_status()
        return r.json()

    def read():
        result = {}
        for n in range(1, 101):
            rows = api("athlete/activities", params={"per_page": 200, "page": n})
            require(isinstance(rows, list))
            if not rows:
                require(
                    len(result) >= 615
                    and any(
                        token(i)
                        == "e6bb951c7c5888b276266b5bd1c166626e665f4e01b60fce4700f96ab86ceb76"
                        for i in result
                    )
                )
                return result
            for r in rows:
                require(r["id"] not in result)
                result[r["id"]] = r
        raise ValueError("Incomplete Strava inventory")

    def write(file, key):
        job = api(
            "uploads",
            data={"data_type": file[0].split(".")[-1], "external_id": "cn-" + key},
            files={"file": file},
        )
        for _ in range(15):
            require(not job.get("error"))
            if job.get("activity_id"):
                return
            time.sleep(5)
            job = api("uploads/" + str(job["id"]))
        raise ValueError("Upload still processing")

    return read, write


def international():
    get = client("garmin.com", "GARMIN_GLOBAL")

    def read():
        result = index(inventory(get))
        require(len(result) >= 616 and 25471815963 in result)
        return result

    def write(file, key):
        # The import acknowledgement can precede Garmin indexing the activity.
        # Issue exactly one POST. Only the destination inventory confirms it.
        get("upload-service/upload/", files={"file": file})
        time.sleep(8)

    return read, write


def deliver(row, name, read, write, load, state, save):
    key = token(row["activityId"])
    entry = state["deliveries"].setdefault(key, {})
    if entry.get(name) == "done":
        return
    recovering = name == "international" and entry.get(name) == "pending"
    require(recovering or name not in entry)
    before = read()
    if recovering:
        candidates = [y for y in before.values() if close(row, y)]
        require(len(candidates) == 1)
        target = candidates[0]
    else:
        require(not any(close(row, y) for y in before.values()))
        file = load()
        entry[name] = "pending"
        save(state)
        write(file, key)
        after = read()
        require(set(before) < set(after) and len(after) == len(before) + 1)
        (new,) = set(after) - set(before)
        target = after[new]
    start, distance, elapsed = fields(row)
    t, meters, seconds = fields(target)
    require(abs((start - t).total_seconds()) <= 15)
    if name == "international":
        require(target["activityType"]["typeKey"] == row["activityType"]["typeKey"])
        require(abs(distance - meters) <= 1 and abs(elapsed - seconds) <= 2)
    entry[name] = "done"
    save(state)


def main():
    require(
        os.environ.get("CN_RELAY") == "verified"
        and os.environ.get("GITHUB_REF") == "refs/heads/master"
    )
    cn = client("garmin.cn", "GARMIN_CN")
    source = index(inventory(cn))
    state = json.loads(STATE.read_text())
    require(674656737 in source and len(source) >= 616)
    historical = sorted(i for i, x in source.items() if x["startTimeGMT"] <= CUTOFF)
    require(token(historical) == state["baseline"])
    active = {token(i) for i, x in source.items() if x["startTimeGMT"] > CUTOFF}
    for key, entry in state["deliveries"].items():
        for name, status in entry.items():
            if status == "pending":
                require(key in active and name == "international")
    targets = {"international": international(), "strava": strava()}
    for i, x in sorted(source.items()):
        if x["startTimeGMT"] <= CUTOFF:
            continue
        if all(state["deliveries"].get(token(i), {}).get(k) == "done" for k in targets):
            continue
        require(not any(close(x, y) for j, y in source.items() if j != i))
        for name, (read, write) in targets.items():
            deliver(x, name, read, write, lambda i=i: original(cn, i), state, persist)


if __name__ == "__main__":
    main()
