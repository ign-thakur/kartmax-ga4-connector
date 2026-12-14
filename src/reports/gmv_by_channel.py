import logging

from src.kx.sites import resolve_website_domain
from src.config.dates import ResolvedDateRange
from src.mcp.report_queries import GMV_METRIC
from src.mcp.run_report_adapter import McpRunReportError, run_report_via_mcp
from src.reports.output import (
    build_report_payload,
    validate_report_rows,
    write_report_json,
)

logger = logging.getLogger(__name__)

REPORT_TYPE = "gmv_by_source"
METRIC_NAME = GMV_METRIC
METRIC_KEY = "gmv"
FILENAME_STEM = "gmv_by_source"


def fetch_gmv_by_source(
    date_range: ResolvedDateRange,
    *,
    property_id: str | None = None,
    allow_empty: bool = False,
) -> dict:
    try:
        resolved_id, data, currency = run_report_via_mcp(
            metric_name=METRIC_NAME,
            date_range=date_range,
            value_key=METRIC_KEY,
            property_id=property_id,
        )
    except McpRunReportError:
        raise

    if data or not allow_empty:
        validate_report_rows(
            data,
            metric_key=METRIC_KEY,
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
    logger.info("GMV by source: %s rows", len(data))
    return payload


def run_and_save_gmv_by_source(date_range: ResolvedDateRange):
    payload = fetch_gmv_by_source(date_range)
    path = write_report_json(payload, FILENAME_STEM)
    return payload, path


# Alias used by the dashboard.
fetch_gmv_by_channel = fetch_gmv_by_source
