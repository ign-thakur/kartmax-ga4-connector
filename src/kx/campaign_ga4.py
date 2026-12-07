"""Push GA4 traffic rows to KX ``campaign-ga4``."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Any

import httpx

from src.config.dates import ResolvedDateRange
from src.kx.sites import KxSite, KxSitesConfig, load_kx_sites_config
from src.mcp.run_report_adapter import McpRunReportError
from src.reports.traffic_by_source import fetch_traffic_by_source

logger = logging.getLogger(__name__)

# KX API still accepts these keys; unused channel-breakdown fields stay empty.
ROW_KEYS = (
    "date",
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_content",
    "device_type",
    "device_os",
    "source",
    "gmv",
    "sessions",
)

DEFAULT_CONCURRENCY = 2


@dataclass(frozen=True)
class KxPushResult:
    site_name: str
    property_id: str
    rows_fetched: int
    rows_posted: int
    rows_failed: int
    errors: tuple[str, ...]


def row_to_kx_payload(row: dict[str, Any], *, property_id: str) -> dict[str, str]:
    """Map a channel-level traffic row to the KX campaign-ga4 body."""
    utm_source = str(row.get("utm_source") or row.get("source") or "")
    return {
        "property_id": str(property_id),
        "date": str(row.get("date") or ""),
        "utm_source": utm_source,
        "utm_medium": "",
        "utm_campaign": "",
        "utm_content": "",
        "device_type": "",
        "device_os": "",
        "source": str(row.get("source") or utm_source),
        "gmv": str(row.get("gmv") or "0.00"),
        "sessions": str(row.get("sessions") or "0"),
    }


def post_campaign_ga4_row(
    *,
    url: str,
    payload: dict[str, str],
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
    try:
        report = fetch_traffic_by_source(
            date_range,
            property_id=site.property_id,
            allow_empty=True,
        )
    except McpRunReportError:
        raise

    rows = list(report.get("data") or [])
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


def push_campaign_ga4_for_range(
    date_range: ResolvedDateRange,
    *,
    dry_run: bool = False,
    limit: int | None = None,
    site_name: str | None = None,
    concurrency: int = DEFAULT_CONCURRENCY,
) -> list[KxPushResult]:
    config = load_kx_sites_config()
    sites = config.sites
    if site_name:
        sites = tuple(s for s in sites if s.name.lower() == site_name.lower())
        if not sites:
            raise ValueError(f"No site named {site_name!r} in KX config.")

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
