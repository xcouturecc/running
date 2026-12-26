import pytest
from tools.activity_audit import classify, pages, timestamp

ROW = {"start_date": "2026-01-01 00:00:00", "distance": 5000, "moving_time": "0:30:00"}
START = timestamp(ROW["start_date"])


def test_matching():
    assert timestamp("2026-01-01T08:00:00+08:00") == START
    assert classify(ROW, [(START + 1, 1800, 4999)]) == "matched"
    assert classify(ROW, [(START, 1800, 4300)]) == "review"
    assert classify(ROW, [(START - 400, 2500, 7500)]) == "review"
    assert classify(ROW, [(START + 28800, 1800, 5000)]) == "review"
    assert classify(ROW, [(START + 86401, 1800, 5000)]) == "unmatched"


def test_pages():
    batches = [[{"id": 1}], [{"id": 2}], []]
    assert list(pages(batches.__getitem__, "id")) == [{"id": 1}, {"id": 2}]
    with pytest.raises(ValueError):
        list(pages(lambda page: [{"id": 1}], "id"))
    with pytest.raises(ValueError):
        list(pages(lambda page: None, "id"))
