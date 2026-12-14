"""Push GA4 traffic rows to KX ``campaign-ga4``."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any

import httpx

from src.config.dates import ResolvedDateRange
from src.kx.sites import KxSite, KxSitesConfig, load_kx_sites_config
from src.mcp.report_queries import (
    CHANNEL_DEVICE_REPORT_DIMENSIONS,
    ORDER_REPORT_DIMENSIONS,
    ORDER_REPORT_METRICS,
    TRAFFIC_REPORT_METRICS,
)
from src.mcp.run_report_adapter import run_report_via_mcp

logger = logging.getLogger(__name__)

DEFAULT_CONCURRENCY = 2

# GA4 reports purchases without a transaction_id under these values.
_MISSING_ORDER_IDS = frozenset({"", "(not set)"})


@dataclass(frozen=True)
class KxPushResult:
    site_name: str
    property_id: str
    rows_fetched: int
    rows_posted: int
    rows_failed: int
    errors: tuple[str, ...]


def row_to_kx_payload(row: dict[str, Any], *, property_id: str) -> dict[str, Any]:
    """Map a date + channel + device row to the KX campaign-ga4 body.

    ``order_id`` is a list of GA4 transaction ids for that date + channel +
    device (empty when there were no orders).
    """
    utm_source = str(row.get("utm_source") or row.get("source") or "")
    return {
        "property_id": str(property_id),
        "date": str(row.get("date") or ""),
        "utm_source": utm_source,
        "utm_medium": "",
        "utm_campaign": "",
        "utm_content": "",
        "device_type": str(row.get("device_type") or ""),
        "device_os": "",
        "source": str(row.get("source") or utm_source),
        "order_id": [str(order_id) for order_id in row.get("order_ids") or []],
        "gmv": str(row.get("gmv") or "0.00"),
        "sessions": str(row.get("sessions") or "0"),
    }


def fetch_order_rows(
    date_range: ResolvedDateRange,
    *,
    property_id: str,
) -> list[dict[str, Any]]:
    """GA4 GMV per date + utm_source + device + transactionId, dropping rows without an order id."""
    _pid, data, _currency = run_report_via_mcp(
        date_range=date_range,
        property_id=property_id,
        metrics=list(ORDER_REPORT_METRICS),
        dimensions=list(ORDER_REPORT_DIMENSIONS),
    )
    rows = [
        row
        for row in data
        if str(row.get("order_id") or "").strip() not in _MISSING_ORDER_IDS
    ]
    dropped = len(data) - len(rows)
    if dropped:
        logger.info(
            "Skipped %s GA4 order rows without transactionId for property %s",
            dropped,
            property_id,
        )
    return rows


def merge_channel_rows(
    traffic_rows: list[dict[str, Any]],
    order_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """One row per date + utm_source + device_type with summed GMV/sessions and its order ids.

    Sources are matched case-insensitively because KX dedupes them that way;
    the first casing GA4 returns is kept.
    """
    merged: dict[tuple[str, str, str], dict[str, Any]] = {}

    def row_key(row: dict[str, Any]) -> tuple[str, str, str]:
        source = str(row.get("utm_source") or row.get("source") or "")
        device = str(row.get("device_type") or "")
        return (str(row.get("date") or ""), source.lower(), device.lower())

    def bucket(row: dict[str, Any]) -> dict[str, Any]:
        key = row_key(row)
        if key not in merged:
            source = str(row.get("utm_source") or row.get("source") or "")
            merged[key] = {
                "date": key[0],
                "utm_source": source,
                "source": source,
                "device_type": str(row.get("device_type") or ""),
                "gmv": 0.0,
                "sessions": 0,
                "order_ids": [],
            }
        return merged[key]

    for row in traffic_rows:
        item = bucket(row)
        item["gmv"] += float(row.get("gmv") or 0)
        item["sessions"] += int(float(row.get("sessions") or 0))

    traffic_keys = set(merged)
    for row in order_rows:
        item = bucket(row)
        order_id = str(row["order_id"])
        if order_id not in item["order_ids"]:
            item["order_ids"].append(order_id)
        if row_key(row) not in traffic_keys:
            # Orders GA4 attributed to a source missing from the traffic report.
            item["gmv"] += float(row.get("gmv") or 0)

    return [
        {**item, "gmv": f"{item['gmv']:.2f}", "sessions": str(item["sessions"])}
        for item in merged.values()
    ]


def fetch_campaign_ga4_rows(
    date_range: ResolvedDateRange,
    *,
    property_id: str,
) -> list[dict[str, Any]]:
    """Date + channel + device rows (GMV, sessions) with their GA4 order ids."""
    _pid, traffic, _currency = run_report_via_mcp(
        date_range=date_range,
        property_id=property_id,
        metrics=list(TRAFFIC_REPORT_METRICS),
        dimensions=list(CHANNEL_DEVICE_REPORT_DIMENSIONS),
    )
    orders = fetch_order_rows(date_range, property_id=property_id)
    return merge_channel_rows(traffic, orders)


def post_campaign_ga4_row(
    *,
    url: str,
    payload: dict[str, Any],
    timeout: float = 30.0,
) -> None:
    # One-shot client per call so workers stay thread-safe.
    response = httpx.post(
        url,
        json=payload,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
        },
        timeout=timeout,
    )
    if response.status_code >= 400:
        body = response.text[:500]
        raise RuntimeError(
            f"KX campaign-ga4 HTTP {response.status_code}: {body}"
        )


def push_traffic_for_site(
    *,
    config: KxSitesConfig,
    site: KxSite,
    date_range: ResolvedDateRange,
    dry_run: bool = False,
    limit: int | None = None,
    concurrency: int = DEFAULT_CONCURRENCY,
) -> KxPushResult:
    rows = fetch_campaign_ga4_rows(date_range, property_id=site.property_id)
    if limit is not None:
        rows = rows[: max(0, limit)]

    url = config.campaign_ga4_url(site)
    if dry_run:
        logger.info(
            "DRY-RUN %s: would post %s rows for %s..%s",
            site.name,
            len(rows),
            date_range.label_start,
            date_range.label_end,
        )
        return KxPushResult(
            site_name=site.name,
            property_id=site.property_id,
            rows_fetched=len(rows),
            rows_posted=len(rows),
            rows_failed=0,
            errors=(),
        )

    posted = 0
    failed = 0
    errors: list[str] = []
    payloads = [
        row_to_kx_payload(row, property_id=site.property_id) for row in rows
    ]
    workers = max(1, min(concurrency, len(payloads) or 1))

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(
                post_campaign_ga4_row,
                url=url,
                payload=payload,
            ): index
            for index, payload in enumerate(payloads, start=1)
        }
        done = 0
        for future in as_completed(futures):
            index = futures[future]
            done += 1
            try:
                future.result()
                posted += 1
            except Exception as exc:
                failed += 1
                message = f"row {index}: {exc}"
                if len(errors) < 20:
                    errors.append(message)
                logger.warning("KX push failed for %s %s", site.name, message)
            if done == 1 or done % 100 == 0 or done == len(payloads):
                logger.info(
                    "Progress %s/%s for %s (ok=%s failed=%s)",
                    done,
                    len(payloads),
                    site.name,
                    posted,
                    failed,
                )

    return KxPushResult(
        site_name=site.name,
        property_id=site.property_id,
        rows_fetched=len(rows),
        rows_posted=posted,
        rows_failed=failed,
        errors=tuple(errors),
    )


def select_sites_to_push(
    config: KxSitesConfig,
    site_name: str | None = None,
) -> tuple[KxSite, ...]:
    """Active sites only; GA4 is never fetched for inactive ones."""
    if site_name:
        matches = tuple(
            s for s in config.sites if s.name.lower() == site_name.lower()
        )
        if not matches:
            raise ValueError(f"No site named {site_name!r} in KX config.")
        inactive = [s.name for s in matches if not s.active]
        if inactive:
            raise ValueError(
                f"Site {inactive[0]!r} is inactive. Activate it on the Site "
                "mappings page (or set active=true in kx-sites.json) to push it."
            )
        return matches

    sites = config.active_sites
    if not sites:
        raise ValueError("No active sites in KX config; nothing to push.")
    return sites


def push_campaign_ga4_for_range(
    date_range: ResolvedDateRange,
    *,
    dry_run: bool = False,
    limit: int | None = None,
    site_name: str | None = None,
    concurrency: int = DEFAULT_CONCURRENCY,
) -> list[KxPushResult]:
    config = load_kx_sites_config()
    sites = select_sites_to_push(config, site_name)
    for skipped in config.sites:
        if not skipped.active and skipped not in sites:
            logger.info("Skipping inactive site %s", skipped.name)

    results: list[KxPushResult] = []
    for site in sites:
        results.append(
            push_traffic_for_site(
                config=config,
                site=site,
                date_range=date_range,
                dry_run=dry_run,
                limit=limit,
                concurrency=concurrency,
            )
        )
    return results
