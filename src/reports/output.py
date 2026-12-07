import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from src.config.settings import OUTPUT_DIR

logger = logging.getLogger(__name__)


def build_report_payload(
    *,
    property_id: str,
    report_type: str,
    start_date: str,
    end_date: str,
    data: list[dict[str, Any]],
    currency: str | None = None,
    website_domain: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "property_id": property_id,
        "website_domain": website_domain or "(not set)",
        "report_type": report_type,
        "start_date": start_date,
        "end_date": end_date,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "data": data,
    }
    if currency is not None:
        payload["currency"] = currency
    return payload


def write_report_json(payload: dict[str, Any], filename_stem: str) -> Path:
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    end_label = payload["end_date"].replace("-", "")
    path = OUTPUT_DIR / f"{filename_stem}_{end_label}.json"
    with path.open("w", encoding="utf-8") as fh:
        json.dump(payload, fh, indent=2, ensure_ascii=False)
    logger.info("Wrote report to %s", path)
    return path


_TRAFFIC_DIM_KEYS = ("utm_source",)


def validate_report_rows(
    rows: list[dict[str, Any]],
    *,
    metric_key: str | None = None,
    metric_keys: list[str] | None = None,
    expect_currency: bool,
    currency: str | None,
    require_traffic_dimensions: bool = False,
) -> None:
    if not rows:
        raise ValueError("GA4 returned no data rows for the requested range.")

    keys = list(metric_keys) if metric_keys is not None else []
    if metric_key is not None and metric_key not in keys:
        keys.append(metric_key)
    if not keys:
        raise ValueError("validate_report_rows requires metric_key or metric_keys.")

    for row in rows:
        if not row.get("date"):
            raise ValueError("Row missing date dimension.")
        has_source = "source" in row or "utm_source" in row
        if not has_source:
            raise ValueError("Row missing source / utm_source dimension.")
        if require_traffic_dimensions:
            for dim_key in _TRAFFIC_DIM_KEYS:
                if dim_key not in row:
                    raise ValueError(f"Row missing traffic dimension '{dim_key}'.")
        for key in keys:
            raw = row.get(key)
            if raw is None:
                raise ValueError(f"Row missing metric '{key}'.")
            try:
                float(raw)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"Non-numeric {key}: {raw!r}") from exc

    if expect_currency and not currency:
        logger.warning("GMV report has no currency_code in GA4 metric metadata.")
