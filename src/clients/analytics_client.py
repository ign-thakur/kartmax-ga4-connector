import logging
from typing import Any

from google.analytics.data_v1beta.types import (
    DateRange,
    Dimension,
    Metric,
    RunReportRequest,
    RunReportResponse,
)

from src.auth.ga4_client import get_ga4_client
from src.mcp.report_queries import (
    DATE_DIMENSION,
    DIMENSION_JSON_KEYS,
    GMV_METRIC,
    METRIC_JSON_KEYS,
    SESSIONS_METRIC,
    SOURCE_DIMENSION,
    TRAFFIC_REPORT_DIMENSIONS,
)

logger = logging.getLogger(__name__)

EVENT_DIMENSION = "eventName"

# Re-export for modules that import dimensions from this client.
__all_dimension_exports__ = (DATE_DIMENSION, SOURCE_DIMENSION, EVENT_DIMENSION)

EVENT_SUMMARY_METRICS = [
    "sessions",
    "eventCount",
    "totalUsers",
    "eventCountPerUser",
    "totalRevenue",
]


def run_source_report(
    *,
    metric_name: str,
    start_date: str,
    end_date: str,
) -> tuple[RunReportResponse, str]:
    """Direct Data API (used for validation tests; production reports use MCP)."""
    return run_report_query(
        dimensions=list(TRAFFIC_REPORT_DIMENSIONS),
        metrics=[metric_name],
        start_date=start_date,
        end_date=end_date,
    )


def run_traffic_report(
    *,
    start_date: str,
    end_date: str,
    metrics: list[str] | None = None,
) -> tuple[RunReportResponse, str]:
    """Direct Data API traffic report (parity tests)."""
    return run_report_query(
        dimensions=list(TRAFFIC_REPORT_DIMENSIONS),
        metrics=list(metrics or [GMV_METRIC, SESSIONS_METRIC]),
        start_date=start_date,
        end_date=end_date,
    )


def run_report_query(
    *,
    dimensions: list[str],
    metrics: list[str],
    start_date: str,
    end_date: str,
) -> tuple[RunReportResponse, str]:
    """Generic GA4 Data API runReport (same style as google-analytics-mcp run_report)."""
    client, property_id = get_ga4_client()

    request = RunReportRequest(
        property=f"properties/{property_id}",
        date_ranges=[DateRange(start_date=start_date, end_date=end_date)],
        dimensions=[Dimension(name=name) for name in dimensions],
        metrics=[Metric(name=name) for name in metrics],
        limit=100_000,
    )
    logger.info(
        "Running GA4 report dims=%s metrics=%s property=%s range=%s..%s",
        dimensions,
        metrics,
        property_id,
        start_date,
        end_date,
    )
    response = client.run_report(request)
    return response, property_id


def format_ga4_date(raw: str) -> str:
    if len(raw) == 8 and raw.isdigit():
        return f"{raw[0:4]}-{raw[4:6]}-{raw[6:8]}"
    return raw


def normalize_source(raw: str | None) -> str:
    if raw is None or raw.strip() == "":
        return "(not set)"
    return raw


def normalize_dimension_value(raw: str | None) -> str:
    return normalize_source(raw)


def format_gmv(raw: str | None) -> str:
    """GMV as a two-decimal numeric string."""
    try:
        return f"{float(raw):.2f}"
    except (TypeError, ValueError):
        return "0.00"


def format_ad_link(website_domain: str | None, landing_path: str | None) -> str:
    """Build a full landing/ad URL from hostName + landingPagePlusQueryString."""
    path = normalize_dimension_value(landing_path)
    host = normalize_dimension_value(website_domain)
    if path in ("(not set)",):
        return path
    if path.startswith("http://") or path.startswith("https://"):
        return path
    if host != "(not set)":
        if path.startswith("/"):
            return f"https://{host}{path}"
        return f"https://{host}/{path}"
    return path


def parse_dimension_metric_rows(
    response: RunReportResponse,
    *,
    dimension_keys: list[str],
    metric_keys: list[str],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for row in response.rows:
        item: dict[str, Any] = {}
        for index, key in enumerate(dimension_keys):
            raw = row.dimension_values[index].value
            if key == "date":
                item[key] = format_ga4_date(raw)
            elif key == "event_name":
                item[key] = raw or "(not set)"
            else:
                item[key] = raw
        for index, key in enumerate(metric_keys):
            item[key] = row.metric_values[index].value
        rows.append(item)
    return rows


def _traffic_row_from_values(
    *,
    dim_vals: list[Any],
    metric_vals: list[Any],
    dimension_headers: list[str],
    metric_headers: list[str],
    metric_json_keys: list[str] | None = None,
) -> dict[str, Any] | None:
    """Build one traffic row from GA4 dimension/metric value lists."""
    if not dim_vals:
        return None

    item: dict[str, Any] = {}
    if dimension_headers:
        for ga4_name, json_key in DIMENSION_JSON_KEYS.items():
            if ga4_name not in dimension_headers:
                continue
            idx = dimension_headers.index(ga4_name)
            if idx >= len(dim_vals):
                continue
            raw = _metric_value_from_dict(dim_vals[idx])
            if json_key == "date":
                item[json_key] = format_ga4_date(str(raw or ""))
            else:
                item[json_key] = normalize_dimension_value(raw)
    else:
        # Fallback positional order matching TRAFFIC_REPORT_DIMENSIONS
        for idx, ga4_name in enumerate(TRAFFIC_REPORT_DIMENSIONS):
            if idx >= len(dim_vals):
                break
            json_key = DIMENSION_JSON_KEYS[ga4_name]
            raw = _metric_value_from_dict(dim_vals[idx])
            if json_key == "date":
                item[json_key] = format_ga4_date(str(raw or ""))
            else:
                item[json_key] = normalize_dimension_value(raw)

    if "utm_source" in item and "source" not in item:
        item["source"] = item["utm_source"]

    wanted_metrics = metric_json_keys or list(METRIC_JSON_KEYS.values())
    json_to_ga4 = {v: k for k, v in METRIC_JSON_KEYS.items()}
    for json_key in wanted_metrics:
        ga4_name = json_to_ga4.get(json_key, json_key)
        metric_idx = 0
        if metric_headers and ga4_name in metric_headers:
            metric_idx = metric_headers.index(ga4_name)
        elif metric_headers and json_key in metric_headers:
            metric_idx = metric_headers.index(json_key)
        elif len(wanted_metrics) > 1 and metric_headers:
            # Positional fallback when headers omit names we expect
            try:
                metric_idx = list(METRIC_JSON_KEYS.values()).index(json_key)
            except ValueError:
                metric_idx = 0
        if metric_idx >= len(metric_vals):
            return None
        metric_raw = _metric_value_from_dict(metric_vals[metric_idx])
        if metric_raw is None:
            return None
        if json_key == "gmv":
            item[json_key] = format_gmv(str(metric_raw))
        else:
            item[json_key] = str(metric_raw)

    if "date" not in item:
        return None
    return item


def _proto_header_names(headers: Any) -> list[str]:
    if not headers:
        return []
    names: list[str] = []
    for header in headers:
        name = getattr(header, "name", None)
        if name:
            names.append(str(name))
    return names


def parse_source_metric_rows(
    response: RunReportResponse,
    *,
    value_key: str,
) -> list[dict[str, Any]]:
    """Parse proto RunReportResponse into traffic rows (single metric)."""
    dimension_headers = _proto_header_names(
        getattr(response, "dimension_headers", None)
    )
    metric_headers = _proto_header_names(getattr(response, "metric_headers", None))
    rows: list[dict[str, Any]] = []
    for row in response.rows:
        item = _traffic_row_from_values(
            dim_vals=list(row.dimension_values),
            metric_vals=list(row.metric_values),
            dimension_headers=dimension_headers,
            metric_headers=metric_headers,
            metric_json_keys=[value_key],
        )
        if item:
            rows.append(item)
    return rows


def parse_traffic_rows(
    response: RunReportResponse,
    *,
    metric_keys: list[str] | None = None,
) -> list[dict[str, Any]]:
    dimension_headers = _proto_header_names(
        getattr(response, "dimension_headers", None)
    )
    metric_headers = _proto_header_names(getattr(response, "metric_headers", None))
    keys = metric_keys or list(METRIC_JSON_KEYS.values())
    rows: list[dict[str, Any]] = []
    for row in response.rows:
        item = _traffic_row_from_values(
            dim_vals=list(row.dimension_values),
            metric_vals=list(row.metric_values),
            dimension_headers=dimension_headers,
            metric_headers=metric_headers,
            metric_json_keys=keys,
        )
        if item:
            rows.append(item)
    return rows


def _metric_value_from_dict(entry: Any) -> str | None:
    if isinstance(entry, dict):
        return entry.get("value")
    return getattr(entry, "value", None)


def _header_names(headers: Any) -> list[str]:
    if not isinstance(headers, list):
        return []
    names: list[str] = []
    for header in headers:
        if isinstance(header, dict):
            name = header.get("name")
        else:
            name = getattr(header, "name", None)
        if name:
            names.append(str(name))
    return names


def parse_source_metric_rows_from_dict(
    payload: dict[str, Any],
    *,
    value_key: str,
) -> list[dict[str, Any]]:
    """Parse GA4 runReport dict into traffic rows (single metric)."""
    return parse_traffic_rows_from_dict(payload, metric_keys=[value_key])


def parse_traffic_rows_from_dict(
    payload: dict[str, Any],
    *,
    metric_keys: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Parse GA4 runReport dict (MCP / proto_to_dict) into traffic rows."""
    dimension_headers = _header_names(
        payload.get("dimension_headers") or payload.get("dimensionHeaders")
    )
    metric_headers = _header_names(
        payload.get("metric_headers") or payload.get("metricHeaders")
    )
    keys = metric_keys or list(METRIC_JSON_KEYS.values())
    raw_rows = payload.get("rows") or []
    rows: list[dict[str, Any]] = []
    for row in raw_rows:
        if not isinstance(row, dict):
            continue
        dim_vals = row.get("dimension_values") or row.get("dimensionValues") or []
        metric_vals = row.get("metric_values") or row.get("metricValues") or []
        item = _traffic_row_from_values(
            dim_vals=dim_vals,
            metric_vals=metric_vals,
            dimension_headers=dimension_headers,
            metric_headers=metric_headers,
            metric_json_keys=keys,
        )
        if item:
            rows.append(item)
    return rows


def extract_currency(response: RunReportResponse) -> str | None:
    metadata = response.metadata
    if metadata and metadata.currency_code:
        return metadata.currency_code
    return None


def extract_currency_from_dict(payload: dict[str, Any]) -> str | None:
    metadata = payload.get("metadata")
    if not isinstance(metadata, dict):
        return None
    code = metadata.get("currency_code") or metadata.get("currencyCode")
    if code:
        return str(code)
    return None