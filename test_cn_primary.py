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


def test_no_replay_or_duplicate():
    import cn_relay as relay

    x = dict(
        activityId=123, startTimeGMT="2026-12-25 00:01:48", distance=1000, duration=380
    )
    dest = {}
    state = {"deliveries": {}}
    sent = []

    def write(file, key):
        sent.append(key)
        dest[99] = x

    def deliver():
        relay.deliver(
            x,
            "global",
            lambda: dict(dest),
            write,
            lambda: b"original",
            state,
            lambda s: None,
        )

    deliver()
    deliver()
    assert len(sent) == 1
    state["deliveries"].clear()
    dest[99] = dict(x, startTimeGMT="2026-12-25 00:01:00")
    with pytest.raises(ValueError):
        deliver()
    dest.clear()

    def timeout(file, key):
        sent.append(key)
        raise TimeoutError()

    with pytest.raises(TimeoutError):
        relay.deliver(
            x,
            "global",
            lambda: dict(dest),
            timeout,
            lambda: b"original",
            state,
            lambda s: None,
        )
    with pytest.raises(ValueError):
        deliver()
    assert len(sent) == 2


def test_partial_inventory_rejected():
    from types import SimpleNamespace

    with pytest.raises(ValueError):
        cn.inventory(lambda path: SimpleNamespace(json=lambda: []))


def test_duplicate_time_offset_and_separate_sessions():
    import cn_relay as relay

    event = dict(startTimeGMT="2026-01-01 12:00:49", distance=7100, duration=2100)
    other = dict(start_date="2026-01-01T12:00:00Z", distance=7100, elapsed_time=2099)
    assert relay.close(event, other)
    other.update(start_date="2026-01-01T20:00:49Z")
    assert relay.close(event, other)
    other.update(start_date="2026-01-01T14:20:00Z", distance=1500, elapsed_time=610)
    assert not relay.close(event, other)


def test_no_write_after_failed_checkpoint():
    import cn_relay as relay

    event = dict(
        activityId=1, startTimeGMT="2026-01-01 12:00:49", distance=7100, duration=2100
    )
    sent = []

    def fail(state):
        raise RuntimeError("checkpoint failed")

    with pytest.raises(RuntimeError):
        relay.deliver(
            event,
            "global",
            dict,
            lambda *args: sent.append(args),
            lambda: b"file",
            {"deliveries": {}},
            fail,
        )
    assert not sent


def test_zero_duration_existing_target():
    import cn_relay as relay

    x = {"start_date": "2024-11-09T03:51:03Z", "distance": 0, "elapsed_time": 0}
    assert relay.fields(x)[1:] == (0, 0)
    assert relay.close(x, x)


def test_incorrect_classification_blocks_replay():
    import cn_relay as relay

    x = row(123, "2026-12-26 08:00:00", "walking")
    x.update(startTimeGMT="2026-12-26 00:00:00")
    target = {}
    state = {"deliveries": {}}
    uploads = []

    def upload(file, key):
        uploads.append(key)
        target[42] = dict(x, activityType={"typeKey": "running"})

    for _ in range(2):
        with pytest.raises(ValueError):
            relay.deliver(
                x,
                "international",
                lambda: dict(target),
                upload,
                lambda: b"file",
                state,
                lambda data: None,
            )
    assert len(uploads) == 1
    assert state["deliveries"][relay.token(123)]["international"] == "pending"


def test_pending_garmin_recovery_never_uploads():
    import cn_relay as relay

    x = row(123, "2026-12-26 08:00:00")
    x["startTimeGMT"] = "2026-12-26 00:00:00"
    entry = {"international": "pending"}
    state = {"deliveries": {relay.token(123): entry}}
    saved = []

    def forbidden(*args):
        pytest.fail("unexpected upload")

    def recover(rows):
        relay.deliver(
            x, "international", lambda: rows, forbidden, forbidden, state, saved.append
        )

    for rows in (
        {},
        {1: x, 2: x},
        {1: dict(x, distance=1200)},
        {1: dict(x, duration=400)},
    ):
        with pytest.raises(ValueError):
            recover(rows)
        assert not saved and entry["international"] == "pending"
    recover({1: x})
    recover({1: x})
    assert len(saved) == 1 and entry["international"] == "done"


def test_garmin_async_ack(monkeypatch):
    import cn_relay as relay

    posts = []
    monkeypatch.setattr(
        relay, "client", lambda *args: lambda path, files: posts.append(files)
    )
    monkeypatch.setattr(relay.time, "sleep", lambda _: None)
    relay.international()[1](b"original", "key")
    assert posts == [{"file": b"original"}]
