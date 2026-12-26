from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parent / "run_page"))
import cn_primary as cn


def row(i, t, k="running"):
    return {
        "activityId": i,
        "startTimeLocal": t,
        "activityType": {"typeKey": k},
        "duration": 300,
        "distance": 1000,
    }


def test_only_runs():
    rows = [row(1, "t"), row(2, "u", "cycling"), row(3, "v", "treadmill_running")]
    assert list(cn.plan(rows)) == ["t", "v"]


def test_conflicts():
    for rows in (
        [],
        [row(1, "a"), row(1, "b")],
        [row(1, "a"), row(2, "a")],
        [row(2, "x", "multi_sport")],
    ):
        with pytest.raises(ValueError):
            cn.plan(rows)


def test_multisport():
    result = cn.plan([row(585811886, "2026-04-19 07:33:40", "multi_sport")])
    assert len(result) == 2 and len({x[0] for x in result.values()}) == 2
