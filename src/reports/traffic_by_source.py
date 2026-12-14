"""Merged GMV + sessions traffic report by UTM and device dimensions (MCP)."""

from __future__ import annotations

import logging

from src.kx.sites import resolve_website_domain
from src.config.dates import ResolvedDateRange
from src.mcp.report_queries import TRAFFIC_REPORT_METRICS, TRAFFIC_ROW_METRIC_KEYS
from src.mcp.run_report_adapter import McpRunReportError, run_report_via_mcp
from src.reports.output import (
    build_report_payload,
    validate_report_rows,
    write_report_json,
)

logger = logging.getLogger(__name__)

REPORT_TYPE = "traffic_by_source"
FILENAME_STEM = "traffic_by_source"
METRIC_KEYS = list(TRAFFIC_ROW_METRIC_KEYS)


def fetch_traffic_by_source(
    date_range: ResolvedDateRange,
    *,
    property_id: str | None = None,
    allow_empty: bool = False,
) -> dict:
    try:
        resolved_id, data, currency = run_report_via_mcp(
            date_range=date_range,
            metrics=list(TRAFFIC_REPORT_METRICS),
            property_id=property_id,
        )
    except McpRunReportError:
        raise

    if data or not allow_empty:
        validate_report_rows(
            data,
            metric_keys=METRIC_KEYS,
            expect_currency=True,
            currency=currency,
            require_traffic_dimensions=True,
        )

    payload = build_report_payload(
        property_id=resolved_id,
        report_type=REPORT_TYPE,
        start_date=date_range.label_start,
        end_date=date_range.label_end,
        currency=currency,
        website_domain=resolve_website_domain(resolved_id),
        data=data,
    )
    logger.info("Traffic by source: %s rows", len(data))
    return payload


def run_and_save_traffic_by_source(date_range: ResolvedDateRange):
    payload = fetch_traffic_by_source(date_range)
    path = write_report_json(payload, FILENAME_STEM)
    return payload, path
