import json
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from src.config.settings import OUTPUT_DIR
from src.kx.sites import load_kx_sites_config

_SAFE_NAME = re.compile(r"^[a-zA-Z0-9_.-]+\.json$")

REPORT_GMV = "gmv_by_channel"
REPORT_SESSIONS = "sessions_by_channel"
# Newer MCP report types (same metrics, source instead of channel group)
REPORT_GMV_ALIASES = (REPORT_GMV, "gmv_by_source", "traffic_by_source")
REPORT_SESSIONS_ALIASES = (REPORT_SESSIONS, "sessions_by_source", "traffic_by_source")


def _validate_filename(filename: str) -> Path:
    if not _SAFE_NAME.match(filename):
        raise ValueError("Invalid report filename.")
    path = (OUTPUT_DIR / filename).resolve()
    if not path.is_relative_to(OUTPUT_DIR.resolve()):
        raise ValueError("Invalid report path.")
    if not path.is_file():
        raise FileNotFoundError(f"Report not found: {filename}")
    return path


def list_reports() -> list[dict[str, Any]]:
    if not OUTPUT_DIR.exists():
        return []

    summaries: list[dict[str, Any]] = []
    for path in sorted(OUTPUT_DIR.glob("*.json"), reverse=True):
        try:
            with path.open(encoding="utf-8") as fh:
                payload = json.load(fh)
        except (json.JSONDecodeError, OSError):
            summaries.append(
                {
                    "filename": path.name,
                    "report_type": "unknown",
                    "start_date": None,
                    "end_date": None,
                    "generated_at": None,
                    "row_count": 0,
                    "currency": None,
                }
            )
            continue

        # Skip non-envelope files (e.g. sample arrays for KX push).
        if not isinstance(payload, dict):
            continue

        summaries.append(
            {
                "filename": path.name,
                "report_type": payload.get("report_type"),
                "property_id": payload.get("property_id"),
                "start_date": payload.get("start_date"),
                "end_date": payload.get("end_date"),
                "generated_at": payload.get("generated_at"),
                "row_count": len(payload.get("data") or []),
                "currency": payload.get("currency"),
            }
        )
    return summaries


def load_report(filename: str) -> dict[str, Any]:
    path = _validate_filename(filename)
    with path.open(encoding="utf-8") as fh:
        return json.load(fh)


def _latest_report_filename(
    *report_types: str, property_id: str | None = None
) -> str | None:
    wanted = set(report_types)
    for summary in list_reports():
        if summary.get("report_type") not in wanted:
            continue
        if property_id and str(summary.get("property_id")) != str(property_id):
            continue
        return summary["filename"]
    return None


def _row_channel(row: dict[str, Any]) -> str:
    for key in ("channel", "utm_source", "source"):
        value = row.get(key)
        if value is not None and str(value).strip() != "":
            return str(value)
    return "(not set)"


def _aggregate_rows(
    payload: dict[str, Any],
    *,
    start_date: str,
    end_date: str,
    metric_key: str,
) -> list[dict[str, Any]]:
    totals: dict[str, float] = {}
    for row in payload.get("data") or []:
        day = row.get("date")
        if not day or day < start_date or day > end_date:
            continue
        channel = _row_channel(row)
        raw = row.get(metric_key)
        if raw is None:
            continue
        totals[channel] = totals.get(channel, 0.0) + float(raw)

    result = [
        {"channel": channel, metric_key: value}
        for channel, value in totals.items()
    ]
    reverse = metric_key == "gmv"
    result.sort(key=lambda item: item[metric_key], reverse=reverse)
    return result


def _default_date_window(dates: list[str]) -> tuple[str, str]:
    """Last 7 days ending at the newest available export day."""
    end = dates[-1]
    start_dt = datetime.strptime(end, "%Y-%m-%d") - timedelta(days=6)
    start = start_dt.strftime("%Y-%m-%d")
    if start < dates[0]:
        start = dates[0]
    return start, end


def get_available_range(property_id: str | None = None) -> dict[str, str | None]:
    """Union of dates present in the latest GMV and sessions exports.

    With ``property_id`` only that store's exports are considered.
    """
    dates: list[str] = []
    found_property = None
    for aliases in (REPORT_GMV_ALIASES, REPORT_SESSIONS_ALIASES):
        filename = _latest_report_filename(*aliases, property_id=property_id)
        if not filename:
            continue
        payload = load_report(filename)
        found_property = found_property or payload.get("property_id")
        dates.extend(row["date"] for row in payload.get("data") or [] if row.get("date"))
    if not dates:
        return {
            "property_id": found_property,
            "min_date": None,
            "max_date": None,
            "default_start": None,
            "default_end": None,
        }
    dates.sort()
    default_start, default_end = _default_date_window(dates)
    return {
        "property_id": found_property,
        "min_date": dates[0],
        "max_date": dates[-1],
        "data_min_date": dates[0],
        "data_max_date": dates[-1],
        "default_start": default_start,
        "default_end": default_end,
    }


# --------------------------------------------------------------------------- stores
# Selectable stores = *active* entries of the Site mappings (.secrets/kx-sites.json).
# A request may only ask for one of those, so ``property_id`` can never read an arbitrary property.


class StoreError(ValueError):
    """The requested store is unknown, inactive, or none are configured."""


def list_active_stores() -> list[dict[str, str]]:
    try:
        sites = load_kx_sites_config().active_sites
    except FileNotFoundError:
        # No site mappings yet: fall back to the property configured in .env.
        env_property = os.getenv("GA4_PROPERTY_ID", "").strip()
        if not env_property:
            return []
        return [{"name": f"Property {env_property}", "property_id": env_property, "site_url": ""}]
    return [
        {"name": s.name, "property_id": s.property_id, "site_url": s.site_url}
        for s in sites
    ]


def default_store_id(stores: list[dict[str, str]]) -> str | None:
    if not stores:
        return None
    env_property = os.getenv("GA4_PROPERTY_ID", "").strip()
    for store in stores:
        if store["property_id"] == env_property:
            return env_property
    return stores[0]["property_id"]


def resolve_store(property_id: str | None) -> dict[str, str]:
    """Return the active store for ``property_id`` (or the default one)."""
    stores = list_active_stores()
    if not stores:
        raise StoreError(
            "No active stores. Add or activate one under Site mappings."
        )
    wanted = (property_id or "").strip() or default_store_id(stores)
    for store in stores:
        if store["property_id"] == wanted:
            return store
    raise StoreError(f"Store {wanted} is not an active store.")


def list_stores_payload() -> dict[str, Any]:
    stores = list_active_stores()
    return {"stores": stores, "default_property_id": default_store_id(stores)}


def get_store_range(property_id: str | None) -> dict[str, Any]:
    """Date bounds for one store.

    Uses that store's latest JSON export when there is one. Stores with no exports
    (live GA4 only) default to the last 7 complete days, ending yesterday.
    """
    store = resolve_store(property_id)
    payload = get_available_range(store["property_id"])
    payload["property_id"] = store["property_id"]
    if not payload.get("default_start"):
        end = date.today() - timedelta(days=1)
        payload["default_start"] = (end - timedelta(days=6)).isoformat()
        payload["default_end"] = end.isoformat()
    return payload
