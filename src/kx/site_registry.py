"""Read, add and update KX site mappings (GA4 property ID <> site token <> site URL).

Backed by ``.secrets/kx-sites.json``. Tokens are never returned in full.
"""

from __future__ import annotations

import json
import os
import re
import threading
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from src.kx import sites as sites_module
from src.kx.sites import KxSite, load_kx_sites_config

_LOCK = threading.Lock()

_PROPERTY_ID = re.compile(r"^\d{1,12}$")
_SITE_TOKEN = re.compile(r"^[A-Za-z0-9_-]{6,128}$")
_MAX_NAME_LENGTH = 100


class SiteRegistryError(ValueError):
    """Invalid site mapping input."""


class SiteNotFoundError(SiteRegistryError):
    """No mapping exists for the property ID."""


class SiteConflictError(SiteRegistryError):
    """A mapping with this property ID already exists."""


def mask_token(token: str) -> str:
    if len(token) <= 8:
        return "••••"
    return f"{token[:4]}…{token[-2:]}"


def public_site(site: KxSite) -> dict[str, Any]:
    return {
        "name": site.name,
        "property_id": site.property_id,
        "site_token_masked": mask_token(site.site_token),
        "site_url": site.site_url,
        "active": site.active,
    }


def _validate_name(name: str) -> str:
    cleaned = (name or "").strip()
    if not cleaned:
        raise SiteRegistryError("name is required.")
    if len(cleaned) > _MAX_NAME_LENGTH:
        raise SiteRegistryError(f"name must be at most {_MAX_NAME_LENGTH} characters.")
    return cleaned


def _validate_property_id(property_id: str) -> str:
    cleaned = (property_id or "").strip()
    if not _PROPERTY_ID.match(cleaned):
        raise SiteRegistryError(
            "property_id must be a numeric GA4 property ID (1–12 digits)."
        )
    return cleaned


def _validate_site_token(token: str) -> str:
    cleaned = (token or "").strip()
    if not _SITE_TOKEN.match(cleaned):
        raise SiteRegistryError(
            "site_token must be 6–128 characters: letters, digits, '-' or '_'."
        )
    return cleaned


def _validate_site_url(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        raise SiteRegistryError("site_url is required.")
    try:
        parsed = urlparse(cleaned)
    except ValueError as exc:
        raise SiteRegistryError("site_url is not a valid URL.") from exc
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise SiteRegistryError("site_url must start with http:// or https://.")
    return cleaned.rstrip("/")


def _sites_path(path: Path | None) -> Path:
    return path or sites_module.DEFAULT_SITES_PATH


def _read_raw(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(
            f"KX sites config not found at {path}. "
            "Copy config/kx-sites.example.json to .secrets/kx-sites.json."
        )
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("sites"), list):
        raise SiteRegistryError("KX sites config is malformed.")
    return raw


def _write_raw(path: Path, raw: dict[str, Any]) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _find_entry(raw: dict[str, Any], property_id: str) -> dict[str, Any] | None:
    for entry in raw["sites"]:
        if isinstance(entry, dict) and str(entry.get("property_id") or "").strip() == property_id:
            return entry
    return None


def list_sites(path: Path | None = None) -> dict[str, Any]:
    config = load_kx_sites_config(_sites_path(path))
    return {
        "api_base_url": config.api_base_url,
        "endpoint": config.endpoint,
        "sites": [public_site(site) for site in config.sites],
    }


def _public_for(property_id: str, path: Path | None) -> dict[str, Any]:
    config = load_kx_sites_config(_sites_path(path))
    for site in config.sites:
        if site.property_id == property_id:
            return public_site(site)
    raise SiteNotFoundError(f"No mapping for property {property_id}.")


def add_site(
    *,
    name: str,
    property_id: str,
    site_token: str,
    site_url: str,
    active: bool = True,
    path: Path | None = None,
) -> dict[str, Any]:
    clean_name = _validate_name(name)
    pid = _validate_property_id(property_id)
    token = _validate_site_token(site_token)
    url = _validate_site_url(site_url)
    target = _sites_path(path)

    with _LOCK:
        raw = _read_raw(target)
        if _find_entry(raw, pid) is not None:
            raise SiteConflictError(f"Property {pid} already has a mapping.")
        raw["sites"].append(
            {
                "name": clean_name,
                "property_id": pid,
                "site_token": token,
                "site_url": url,
                "active": bool(active),
            }
        )
        _write_raw(target, raw)
    return _public_for(pid, path)


def update_site(
    property_id: str,
    *,
    name: str | None = None,
    site_url: str | None = None,
    site_token: str | None = None,
    active: bool | None = None,
    path: Path | None = None,
) -> dict[str, Any]:
    pid = _validate_property_id(property_id)
    target = _sites_path(path)

    with _LOCK:
        raw = _read_raw(target)
        entry = _find_entry(raw, pid)
        if entry is None:
            raise SiteNotFoundError(f"No mapping for property {pid}.")
        if name is not None:
            entry["name"] = _validate_name(name)
        if site_url is not None:
            entry["site_url"] = _validate_site_url(site_url)
        if site_token is not None:
            entry["site_token"] = _validate_site_token(site_token)
        if active is not None:
            entry["active"] = bool(active)
        _write_raw(target, raw)
    return _public_for(pid, path)
