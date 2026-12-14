"""Shared GA4 run_report parameters for KartmaX traffic reports."""

from __future__ import annotations

DATE_DIMENSION = "date"
UTM_SOURCE_DIMENSION = "sessionSource"
ORDER_ID_DIMENSION = "transactionId"
DEVICE_TYPE_DIMENSION = "deviceCategory"

REPORT_LIMIT = 100_000

GMV_METRIC = "grossPurchaseRevenue"
SESSIONS_METRIC = "sessions"

# Channel-level only: one GA4 row per date + utm_source (sessionSource).
TRAFFIC_REPORT_DIMENSIONS = [
    DATE_DIMENSION,
    UTM_SOURCE_DIMENSION,
]

TRAFFIC_REPORT_METRICS = [GMV_METRIC, SESSIONS_METRIC]

# KX push: one GA4 row per date + utm_source + device_type (deviceCategory).
CHANNEL_DEVICE_REPORT_DIMENSIONS = [
    DATE_DIMENSION,
    UTM_SOURCE_DIMENSION,
    DEVICE_TYPE_DIMENSION,
]

# Order-level: one GA4 row per date + utm_source + device_type + transactionId.
ORDER_REPORT_DIMENSIONS = [
    DATE_DIMENSION,
    UTM_SOURCE_DIMENSION,
    DEVICE_TYPE_DIMENSION,
    ORDER_ID_DIMENSION,
]
ORDER_REPORT_METRICS = [GMV_METRIC]

# GA4 dimension name → JSON / KX-aligned column
DIMENSION_JSON_KEYS: dict[str, str] = {
    DATE_DIMENSION: "date",
    UTM_SOURCE_DIMENSION: "utm_source",
    DEVICE_TYPE_DIMENSION: "device_type",
    ORDER_ID_DIMENSION: "order_id",
}

METRIC_JSON_KEYS: dict[str, str] = {
    GMV_METRIC: "gmv",
    SESSIONS_METRIC: "sessions",
}

TRAFFIC_ROW_METRIC_KEYS = [
    METRIC_JSON_KEYS[name] for name in TRAFFIC_REPORT_METRICS
]
