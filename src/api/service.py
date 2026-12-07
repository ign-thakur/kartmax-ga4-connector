"""Orchestrate MCP source reports for REST responses."""

from __future__ import annotations

from typing import Any

from src.api.schemas import (
    GmvSourceRow,
    HealthMcpStatus,
    HealthResponse,
    SessionsSourceRow,
    SourceReportResponse,
    TrafficSourceRow,
)
from src.api.validation import validate_property_id, validate_report_date_range
from src.config.dates import ResolvedDateRange
from src.mcp.client import check_mcp_connectivity, run_mcp_connectivity_check
from src.reports.gmv_by_channel import (
    METRIC_KEY as GMV_METRIC_KEY,
    REPORT_TYPE as GMV_REPORT_TYPE,
    fetch_gmv_by_source,
)
from src.reports.sessions_by_channel import (
    METRIC_KEY as SESSIONS_METRIC_KEY,
    REPORT_TYPE as SESSIONS_REPORT_TYPE,
    fetch_sessions_by_source,
)
from src.reports.traffic_by_source import (
    METRIC_KEYS as TRAFFIC_METRIC_KEYS,
    REPORT_TYPE as TRAFFIC_REPORT_TYPE,
    fetch_traffic_by_source,
)

def _date_range(start_date: str, end_date: str) -> ResolvedDateRange:
    return ResolvedDateRange(
        start_date=start_date,
        end_date=end_date,
        label_start=start_date,
        label_end=end_date,
    )


def _dimension_fields(row: dict[str, Any]) -> dict[str, Any]:
    utm_source = row.get("utm_source") or row.get("source") or "(not set)"
    return {
        "date": row["date"],
        "utm_source": utm_source,
        "source": utm_source,
    }


def _numeric_rows(
    payload: dict[str, Any],
    *,
    metric_keys: list[str],
    row_model: type,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in payload.get("data") or []:
        fields = _dimension_fields(row)
        for key in metric_keys:
            raw = row.get(key)
            if raw is None:
                raise ValueError(f"Row missing metric '{key}'.")
            value = float(raw)
            fields[key] = round(value, 2) if key == "gmv" else value
        model = row_model.model_validate(fields)
        rows.append(model.model_dump())
    return rows


def fetch_gmv_report_for_api(
    *,
    property_id: str,
    start_date: str,
    end_date: str,
) -> SourceReportResponse:
    pid = validate_property_id(property_id)
    start, end = validate_report_date_range(start_date, end_date)
    payload = fetch_gmv_by_source(
        _date_range(start, end),
        property_id=pid,
        allow_empty=True,
    )
    return SourceReportResponse(
        report_type=GMV_REPORT_TYPE,
        property_id=str(payload["property_id"]),
        website_domain=payload.get("website_domain"),
        currency=payload.get("currency"),
        start_date=payload["start_date"],
        end_date=payload["end_date"],
        data=_numeric_rows(
            payload,
            metric_keys=[GMV_METRIC_KEY],
            row_model=GmvSourceRow,
        ),
    )


def fetch_sessions_report_for_api(
    *,
    property_id: str,
    start_date: str,
    end_date: str,
) -> SourceReportResponse:
    pid = validate_property_id(property_id)
    start, end = validate_report_date_range(start_date, end_date)
    payload = fetch_sessions_by_source(
        _date_range(start, end),
        property_id=pid,
        allow_empty=True,
    )
    return SourceReportResponse(
        report_type=SESSIONS_REPORT_TYPE,
        property_id=str(payload["property_id"]),
        website_domain=payload.get("website_domain"),
        currency=payload.get("currency"),
        start_date=payload["start_date"],
        end_date=payload["end_date"],
        data=_numeric_rows(
            payload,
            metric_keys=[SESSIONS_METRIC_KEY],
            row_model=SessionsSourceRow,
        ),
    )


def fetch_traffic_report_for_api(
    *,
    property_id: str,
    start_date: str,
    end_date: str,
) -> SourceReportResponse:
    pid = validate_property_id(property_id)
    start, end = validate_report_date_range(start_date, end_date)
    payload = fetch_traffic_by_source(
        _date_range(start, end),
        property_id=pid,
        allow_empty=True,
    )
    return SourceReportResponse(
        report_type=TRAFFIC_REPORT_TYPE,
        property_id=str(payload["property_id"]),
        website_domain=payload.get("website_domain"),
        currency=payload.get("currency"),
        start_date=payload["start_date"],
        end_date=payload["end_date"],
        data=_numeric_rows(
            payload,
            metric_keys=list(TRAFFIC_METRIC_KEYS),
            row_model=TrafficSourceRow,
        ),
    )


def build_health_response() -> HealthResponse:
    result = run_mcp_connectivity_check()
    connector = "ok" if result.connected else "degraded"
    status = "ok" if result.ok else "degraded"
    return HealthResponse(
        status=status,
        connector=connector,
        mcp=HealthMcpStatus(
            connected=result.connected,
            run_report_available=result.run_report_available,
            error_message=result.error_message,
        ),
    )


async def build_health_response_async() -> HealthResponse:
    result = await check_mcp_connectivity()
    connector = "ok" if result.connected else "degraded"
    status = "ok" if result.ok else "degraded"
    return HealthResponse(
        status=status,
        connector=connector,
        mcp=HealthMcpStatus(
            connected=result.connected,
            run_report_available=result.run_report_available,
            error_message=result.error_message,
        ),
    )
