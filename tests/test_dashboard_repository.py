import json

import pytest

from src.dashboard import repository


def test_list_reports_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(repository, "OUTPUT_DIR", tmp_path)
    assert repository.list_reports() == []


def test_list_reports_skips_json_arrays(tmp_path, monkeypatch):
    monkeypatch.setattr(repository, "OUTPUT_DIR", tmp_path)
    (tmp_path / "kx_campaign_ga4_sample_10.json").write_text(
        json.dumps([{"property_id": "1"}]),
        encoding="utf-8",
    )
    (tmp_path / "traffic_by_source_20261206.json").write_text(
        json.dumps(
            {
                "report_type": "traffic_by_source",
                "property_id": "352673114",
                "start_date": "2026-12-06",
                "end_date": "2026-12-06",
                "data": [{"date": "2026-12-06", "utm_source": "google", "gmv": "10"}],
            }
        ),
        encoding="utf-8",
    )
    reports = repository.list_reports()
    assert len(reports) == 1
    assert reports[0]["report_type"] == "traffic_by_source"
    assert repository.get_available_range()["property_id"] == "352673114"


def test_load_report_rejects_path_traversal(tmp_path, monkeypatch):
    monkeypatch.setattr(repository, "OUTPUT_DIR", tmp_path)
    with pytest.raises((ValueError, FileNotFoundError)):
        repository.load_report("../outside.json")


def test_available_range_is_per_store(tmp_path, monkeypatch):
    monkeypatch.setattr(repository, "OUTPUT_DIR", tmp_path)
    for property_id, day in (("111", "2026-12-01"), ("222", "2026-11-05")):
        (tmp_path / f"traffic_by_source_{property_id}.json").write_text(
            json.dumps(
                {
                    "report_type": "traffic_by_source",
                    "property_id": property_id,
                    "data": [{"date": day, "utm_source": "google", "gmv": "1"}],
                }
            ),
            encoding="utf-8",
        )
    assert repository.get_available_range("222")["max_date"] == "2026-11-05"
    assert repository.get_available_range("111")["max_date"] == "2026-12-01"
    assert repository.get_available_range("999")["max_date"] is None


def test_aggregate_by_channel_in_range():
    payload = {
        "data": [
            {"date": "2026-11-01", "channel": "Direct", "gmv": "100"},
            {"date": "2026-11-02", "channel": "Direct", "gmv": "50"},
            {"date": "2026-11-02", "channel": "Organic Search", "gmv": "25"},
            {"date": "2026-11-05", "channel": "Direct", "gmv": "999"},
        ],
    }
    rows = repository._aggregate_rows(
        payload, start_date="2026-11-01", end_date="2026-11-02", metric_key="gmv"
    )
    assert {row["channel"]: row["gmv"] for row in rows} == {
        "Direct": 150.0,
        "Organic Search": 25.0,
    }