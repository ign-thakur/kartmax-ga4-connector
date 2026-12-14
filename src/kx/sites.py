"""Load KX site token / property_id config from ``.secrets/kx-sites.json``."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from src.config.settings import PROJECT_ROOT

DEFAULT_SITES_PATH = PROJECT_ROOT / ".secrets" / "kx-sites.json"


@dataclass(frozen=True)
class KxSite:
    name: str
    property_id: str
    site_token: str
    site_url: str = ""
    active: bool = True


@dataclass(frozen=True)
class KxSitesConfig:
    api_base_url: str
    endpoint: str
    sites: tuple[KxSite, ...]

    @property
    def active_sites(self) -> tuple[KxSite, ...]:
        """Only active sites are fetched from GA4 and pushed to KX."""
        return tuple(site for site in self.sites if site.active)

    def campaign_ga4_url(self, site: KxSite) -> str:
        base = self.api_base_url.rstrip("/")
        return f"{base}/{site.site_token}/{self.endpoint}"


def load_kx_sites_config(path: Path | None = None) -> KxSitesConfig:
    config_path = path or DEFAULT_SITES_PATH
    if not config_path.exists():
        raise FileNotFoundError(
            f"KX sites config not found at {config_path}. "
            "Copy config/kx-sites.example.json to .secrets/kx-sites.json."
        )
    raw = json.loads(config_path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError("KX sites config must be a JSON object.")

    api_base = str(raw.get("kx_api_base_url") or "").strip()
    endpoint = str(raw.get("endpoint") or "campaign-ga4").strip()
    if not api_base:
        raise ValueError("kx_api_base_url is required in KX sites config.")

    sites_raw = raw.get("sites")
    if not isinstance(sites_raw, list) or not sites_raw:
        raise ValueError("sites must be a non-empty array in KX sites config.")

    sites: list[KxSite] = []
    for entry in sites_raw:
        if not isinstance(entry, dict):
            raise ValueError("Each sites[] entry must be an object.")
        name = str(entry.get("name") or "").strip() or "unnamed"
        property_id = str(entry.get("property_id") or "").strip()
        site_token = str(entry.get("site_token") or "").strip()
        if not property_id:
            raise ValueError(f"Site {name!r} is missing property_id.")
        if not site_token:
            raise ValueError(
                f"Site {name!r} is missing site_token. "
                "Add it to .secrets/kx-sites.json."
            )
        active = entry.get("active", True)
        if not isinstance(active, bool):
            raise ValueError(f"Site {name!r}: active must be true or false.")
        sites.append(
            KxSite(
                name=name,
                property_id=property_id,
                site_token=site_token,
                site_url=str(entry.get("site_url") or "").strip(),
                active=active,
            )
        )

    return KxSitesConfig(
        api_base_url=api_base,
        endpoint=endpoint,
        sites=tuple(sites),
    )


def find_site(property_id: str | None) -> KxSite | None:
    """The mapped site for a GA4 property, or None (also when the config is unreadable)."""
    try:
        config = load_kx_sites_config()
    except (OSError, ValueError):
        return None
    wanted = str(property_id or "").strip()
    return next((s for s in config.sites if s.property_id == wanted), None)


def resolve_website_domain(property_id: str | None) -> str | None:
    """Host of the store's site URL (e.g. www.williampenn.net), for report labels."""
    site = find_site(property_id)
    if not site or not site.site_url:
        return None
    return urlparse(site.site_url).netloc or None
