import sys
from pathlib import Path

import polyline

sys.path.insert(0, str(Path(__file__).parent / "run_page"))

import generator  # noqa: E402
from generator import Activity, Generator  # noqa: E402
from keep_locations import assign_treadmill_cities, region  # noqa: E402


def test_export_does_not_trim_database_or_borrow_previous_track(tmp_path, monkeypatch):
    monkeypatch.setattr(generator, "IGNORE_BEFORE_SAVING", False)
    monkeypatch.setattr(generator, "filter_out", lambda p: p[1:-1] if p else None)
    db = Generator(str(tmp_path / "test.db"))
    raw = polyline.encode([(32, 118), (32.01, 118.01), (32.02, 118.02)])
    for i, route in enumerate([raw, None], 1):
        db.session.add(
            Activity(
                run_id=i,
                type="Run",
                subtype="Run",
                distance=1000,
                start_date_local=f"2026-01-0{i} 12:00:00",
                summary_polyline=route,
            )
        )
    db.session.commit()
    for _ in range(3):
        first, second = db.load()
        db.session.commit()
        assert first["summary_polyline"] == raw[1:-1]
        assert second["summary_polyline"] is None
        assert second["subtype"] == "Run"
        assert db.session.get(Activity, 1).summary_polyline == raw
    db.session.close()


def run(day, city, sport="Run"):
    return {
        "start_date_local": f"2026-04-{day} 12:00:00",
        "type": sport,
        "name": f"{sport} from keep",
        "location_country": str({"city": city, "latitude": 30}),
        "summary_polyline": "old",
    }


def test_treadmill_city_inference_preserves_source_and_never_copies_gps():
    before, after = run(27, "南京市"), run(29, "南京市")
    indoor = [run(28, "杭州市", "VirtualRun") for _ in range(3)]
    assign_treadmill_cities([before, *indoor, after])
    for entry in indoor:
        assert region(entry)["city"] == "南京市"
        assert "inferred" in entry["location_country"]
        assert "latitude" not in entry["location_country"]
        assert entry["summary_polyline"] is None


def test_treadmill_does_not_infer_across_travel_or_long_gaps():
    for after in [run(29, "南京市"), run(30, "信阳市"), None]:
        indoor = run(27, "杭州市", "VirtualRun")
        activities = [run(26, "信阳市"), indoor]
        if after:
            activities.append(after)
        assign_treadmill_cities(activities)
        assert region(indoor)["city"] == "杭州市"
        assert "inferred" not in indoor["location_country"]
        assert indoor["summary_polyline"] is None
