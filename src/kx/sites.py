"""Load KX site token / property_id config from ``.secrets/kx-sites.json``."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from src.config.settings import PROJECT_ROOT

DEFAULT_SITES_PATH = PROJECT_ROOT / ".secrets" / "kx-sites.json"


@dataclass(frozen=True)
class KxSite:
    name: str
    property_id: str
    site_token: str


@dataclass(frozen=True)
class KxSitesConfig:
    api_base_url: str
    endpoint: str
    sites: tuple[KxSite, ...]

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
        sites.append(
            KxSite(name=name, property_id=property_id, site_token=site_token)
        )

    return KxSitesConfig(
        api_base_url=api_base,
        endpoint=endpoint,
        sites=tuple(sites),
    )


def config_to_dict(config: KxSitesConfig) -> dict[str, Any]:
    return {
        "kx_api_base_url": config.api_base_url,
        "endpoint": config.endpoint,
        "sites": [
            {
                "name": site.name,
                "property_id": site.property_id,
                "site_token": site.site_token,
            }
            for site in config.sites
        ],
    }
