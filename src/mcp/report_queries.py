"""Shared GA4 run_report parameters for KartmaX traffic reports."""

from __future__ import annotations

DATE_DIMENSION = "date"
UTM_SOURCE_DIMENSION = "sessionSource"

# Backward-compatible aliases
SOURCE_DIMENSION = UTM_SOURCE_DIMENSION

REPORT_LIMIT = 100_000

GMV_METRIC = "grossPurchaseRevenue"
SESSIONS_METRIC = "sessions"

# Channel-level only: one GA4 row per date + utm_source (sessionSource).
TRAFFIC_REPORT_DIMENSIONS = [
    DATE_DIMENSION,
    UTM_SOURCE_DIMENSION,
]

# Alias used by older single-metric call sites
SOURCE_REPORT_DIMENSIONS = TRAFFIC_REPORT_DIMENSIONS

TRAFFIC_REPORT_METRICS = [GMV_METRIC, SESSIONS_METRIC]

# GA4 dimension name → JSON / KX-aligned column
DIMENSION_JSON_KEYS: dict[str, str] = {
    DATE_DIMENSION: "date",
    UTM_SOURCE_DIMENSION: "utm_source",
}

METRIC_JSON_KEYS: dict[str, str] = {
    GMV_METRIC: "gmv",
    SESSIONS_METRIC: "sessions",
}

TRAFFIC_ROW_DIMENSION_KEYS = [
    DIMENSION_JSON_KEYS[name] for name in TRAFFIC_REPORT_DIMENSIONS
]
TRAFFIC_ROW_METRIC_KEYS = [
    METRIC_JSON_KEYS[name] for name in TRAFFIC_REPORT_METRICS
]
