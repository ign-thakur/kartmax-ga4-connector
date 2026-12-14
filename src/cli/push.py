import logging

import typer

from src.config.dates import resolve_date_range
from src.kx.campaign_ga4 import push_campaign_ga4_for_range
from src.mcp.run_report_adapter import McpRunReportError

logger = logging.getLogger(__name__)

push_app = typer.Typer(help="Push GA4 report data to KartmaX Engine (KX) APIs.")


@push_app.command("campaign-ga4")
def campaign_ga4(
    start_date: str | None = typer.Option(
        None, "--start-date", help="YYYY-MM-DD or preset name"
    ),
    end_date: str | None = typer.Option(
        None, "--end-date", help="YYYY-MM-DD or preset name"
    ),
    preset: str | None = typer.Option(
        None,
        "--preset",
        help="yesterday | last-7-days | last-30-days | this-month",
    ),
    site_name: str | None = typer.Option(
        None,
        "--site",
        help="Optional site name filter from kx-sites.json (must be active)",
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Fetch GA4 only; do not POST to KX"
    ),
    limit: int | None = typer.Option(
        None, "--limit", help="Optional max rows to post per site (debug)"
    ),
):
    """Fetch date + channel + device GMV, sessions and order ids via MCP and POST each row to KX campaign-ga4."""
    try:
        date_range = resolve_date_range(start_date, end_date, preset=preset)
    except ValueError as exc:
        typer.echo(f"Invalid date parameters: {exc}")
        raise typer.Exit(code=1) from exc

    try:
        results = push_campaign_ga4_for_range(
            date_range,
            dry_run=dry_run,
            limit=limit,
            site_name=site_name,
        )
    except FileNotFoundError as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc
    except ValueError as exc:
        typer.echo(str(exc))
        raise typer.Exit(code=1) from exc
    except McpRunReportError as exc:
        logger.exception("GA4 MCP fetch failed")
        typer.echo(f"GA4 fetch failed: {exc}")
        raise typer.Exit(code=1) from exc
    except Exception as exc:
        logger.exception("KX campaign-ga4 push failed")
        typer.echo(f"Push failed: {exc}")
        raise typer.Exit(code=1) from exc

    any_failed = False
    for result in results:
        mode = "dry-run" if dry_run else "posted"
        typer.echo(
            f"{result.site_name} ({result.property_id}): "
            f"fetched={result.rows_fetched} {mode}={result.rows_posted} "
            f"failed={result.rows_failed}"
        )
        for err in result.errors:
            typer.echo(f"  error: {err}")
        if result.rows_failed:
            any_failed = True

    if any_failed:
        raise typer.Exit(code=1)
