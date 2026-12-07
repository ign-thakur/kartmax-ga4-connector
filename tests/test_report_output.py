from src.clients.analytics_client import (
    format_ga4_date,
    format_gmv,
    normalize_source,
    parse_source_metric_rows,
    parse_traffic_rows_from_dict,
)
from src.mcp.report_queries import TRAFFIC_REPORT_DIMENSIONS
from src.reports.output import build_report_payload, validate_report_rows


class _DimValue:
    def __init__(self, value):
        self.value = value


class _MetricValue:
    def __init__(self, value):
        self.value = value


class _Row:
    def __init__(self, dims, metric):
        self.dimension_values = [_DimValue(v) for v in dims]
        self.metric_values = [_MetricValue(metric)]


class _Header:
    def __init__(self, name):
        self.name = name


class _Response:
    def __init__(self, rows):
        self.rows = rows
        self.dimension_headers = [_Header(n) for n in TRAFFIC_REPORT_DIMENSIONS]
        self.metric_headers = [_Header("grossPurchaseRevenue")]


def test_format_ga4_date():
    assert format_ga4_date("20261101") == "2026-11-01"


def test_normalize_source():
    assert normalize_source("") == "(not set)"
    assert normalize_source("google") == "google"
    assert normalize_source("(direct)") == "(direct)"


def test_format_gmv_two_decimals():
    assert format_gmv("170234.0001") == "170234.00"
    assert format_gmv("12.5") == "12.50"


def test_parse_source_metric_rows_proto():
    response = _Response(
        [
            _Row(["20261101", "google"], "150000.5"),
            _Row(["20261101", ""], "10"),
        ]
    )
    rows = parse_source_metric_rows(response, value_key="gmv")
    assert rows[0]["date"] == "2026-11-01"
    assert rows[0]["utm_source"] == "google"
    assert rows[0]["source"] == "google"
    assert rows[0]["gmv"] == "150000.50"
    assert rows[1]["utm_source"] == "(not set)"


def test_validate_report_rows_source():
    validate_report_rows(
        [
            {
                "date": "2026-11-01",
                "utm_source": "bing",
                "source": "bing",
                "sessions": "12",
            }
        ],
        metric_key="sessions",
        expect_currency=False,
        currency=None,
        require_traffic_dimensions=True,
    )


def test_parse_traffic_merged_metrics():
    payload = {
        "dimension_headers": [{"name": n} for n in TRAFFIC_REPORT_DIMENSIONS],
        "metric_headers": [
            {"name": "grossPurchaseRevenue"},
            {"name": "sessions"},
        ],
        "rows": [
            {
                "dimension_values": [
                    {"value": "20261101"},
                    {"value": "google"},
                ],
                "metric_values": [{"value": "100"}, {"value": "5"}],
            }
        ],
    }
    rows = parse_traffic_rows_from_dict(payload)
    assert rows[0]["gmv"] == "100.00"
    assert rows[0]["sessions"] == "5"
    assert rows[0]["utm_source"] == "google"


def test_build_report_payload_includes_currency_and_website_domain():
    payload = build_report_payload(
        property_id="352673114",
        report_type="traffic_by_source",
        start_date="2026-11-01",
        end_date="2026-11-17",
        currency="INR",
        website_domain="www.example.com",
        data=[
            {
                "date": "2026-11-01",
                "utm_source": "google",
                "source": "google",
                "gmv": "10.00",
                "sessions": "1",
            }
        ],
    )
    assert payload["property_id"] == "352673114"
    assert payload["website_domain"] == "www.example.com"
    assert payload["currency"] == "INR"
    assert payload["report_type"] == "traffic_by_source"
    assert "generated_at" in payload
