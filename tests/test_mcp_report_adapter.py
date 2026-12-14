import json
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest

from src.clients.analytics_client import parse_traffic_rows_from_dict
from src.config.dates import ResolvedDateRange
from src.mcp.report_queries import TRAFFIC_REPORT_DIMENSIONS, TRAFFIC_REPORT_METRICS
from src.mcp.run_report_adapter import (
    McpRunReportError,
    build_run_report_arguments,
    run_report_via_mcp,
)


def _full_dim_values(
    *,
    date: str = "20261118",
    source: str = "google",
) -> list[dict[str, str]]:
    return [
        {"value": date},
        {"value": source},
    ]


def test_build_run_report_arguments():
    date_range = ResolvedDateRange(
        start_date="2026-11-01",
        end_date="2026-11-07",
        label_start="2026-11-01",
        label_end="2026-11-07",
    )
    args = build_run_report_arguments(
        metric_name="grossPurchaseRevenue",
        date_range=date_range,
        property_id="123",
    )
    assert args["property_id"] == "123"
    assert args["dimensions"] == list(TRAFFIC_REPORT_DIMENSIONS)
    assert args["metrics"] == ["grossPurchaseRevenue"]
    assert args["date_ranges"][0]["start_date"] == "2026-11-01"

    merged = build_run_report_arguments(
        date_range=date_range,
        property_id="123",
        metrics=list(TRAFFIC_REPORT_METRICS),
    )
    assert merged["metrics"] == list(TRAFFIC_REPORT_METRICS)


def test_parse_traffic_rows_from_dict_uses_dimension_headers_order():
    payload = {
        "dimension_headers": [
            {"name": "sessionSource"},
            {"name": "date"},
        ],
        "metric_headers": [
            {"name": "grossPurchaseRevenue"},
            {"name": "sessions"},
        ],
        "rows": [
            {
                "dimension_values": [
                    {"value": "duckduckgo"},
                    {"value": "20261118"},
                ],
                "metric_values": [{"value": "12.5"}, {"value": "4"}],
            }
        ],
    }
    rows = parse_traffic_rows_from_dict(payload)
    assert rows == [
        {
            "date": "2026-11-18",
            "utm_source": "duckduckgo",
            "source": "duckduckgo",
            "gmv": "12.50",
            "sessions": "4",
        },
    ]


def test_parse_traffic_rows_from_dict_maps_transaction_id_to_order_id():
    payload = {
        "dimension_headers": [
            {"name": "date"},
            {"name": "sessionSource"},
            {"name": "transactionId"},
        ],
        "metric_headers": [{"name": "grossPurchaseRevenue"}],
        "rows": [
            {
                "dimension_values": [
                    {"value": "20261130"},
                    {"value": "google"},
                    {"value": "WP-10001"},
                ],
                "metric_values": [{"value": "1499"}],
            }
        ],
    }
    rows = parse_traffic_rows_from_dict(payload, metric_keys=["gmv"])
    assert rows == [
        {
            "date": "2026-11-30",
            "utm_source": "google",
            "order_id": "WP-10001",
            "source": "google",
            "gmv": "1499.00",
        },
    ]


def test_parse_source_metric_rows_from_dict_preserves_raw_source():
    payload = {
        "dimension_headers": [{"name": n} for n in TRAFFIC_REPORT_DIMENSIONS],
        "metric_headers": [{"name": "sessions"}],
        "rows": [
            {
                "dimension_values": _full_dim_values(source="google"),
                "metric_values": [{"value": "99"}],
            },
            {
                "dimension_values": _full_dim_values(source="(direct)"),
                "metric_values": [{"value": "1"}],
            },
        ],
    }
    rows = parse_traffic_rows_from_dict(payload, metric_keys=["sessions"])
    assert rows[0]["utm_source"] == "google"
    assert rows[0]["source"] == "google"
    assert rows[0]["sessions"] == "99"
    assert rows[1]["utm_source"] == "(direct)"


@patch("src.mcp.run_report_adapter.call_mcp_tool", new_callable=AsyncMock)
def test_run_report_via_mcp_success(mock_call):
    ga4_payload = {
        "dimension_headers": [{"name": n} for n in TRAFFIC_REPORT_DIMENSIONS],
        "metric_headers": [{"name": "sessions"}],
        "rows": [
            {
                "dimension_values": _full_dim_values(source="facebook.com"),
                "metric_values": [{"value": "10"}],
            }
        ],
        "metadata": {"currency_code": "INR"},
    }
    mock_call.return_value = SimpleNamespace(
        is_error=False,
        content=[SimpleNamespace(text=json.dumps(ga4_payload))],
    )
    date_range = ResolvedDateRange(
        start_date="yesterday",
        end_date="yesterday",
        label_start="2026-11-18",
        label_end="2026-11-18",
    )
    property_id, data, currency = run_report_via_mcp(
        metric_name="sessions",
        date_range=date_range,
        value_key="sessions",
        property_id="352673114",
    )
    assert property_id == "352673114"
    assert currency == "INR"
    assert data[0]["utm_source"] == "facebook.com"
    mock_call.assert_awaited_once()
    assert mock_call.await_args.kwargs.get("authenticated") is True


@patch("src.mcp.run_report_adapter.call_mcp_tool", new_callable=AsyncMock)
def test_run_report_via_mcp_tool_error(mock_call):
    mock_call.return_value = SimpleNamespace(
        is_error=True,
        content=[SimpleNamespace(text=json.dumps({"error": "Missing OAuth access token"}))],
    )
    date_range = ResolvedDateRange(
        start_date="yesterday",
        end_date="yesterday",
        label_start="2026-11-18",
        label_end="2026-11-18",
    )
    with pytest.raises(McpRunReportError, match="OAuth"):
        run_report_via_mcp(
            metric_name="sessions",
            date_range=date_range,
            value_key="sessions",
            property_id="352673114",
        )
