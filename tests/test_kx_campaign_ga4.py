import json
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from src.config.dates import ResolvedDateRange
from src.dashboard.app import sites_router
from src.dashboard.auth import require_user_api, require_user_page
from src.kx import site_registry
from src.kx import sites as sites_module
from src.kx.campaign_ga4 import (
    fetch_campaign_ga4_rows,
    merge_channel_rows,
    row_to_kx_payload,
    select_sites_to_push,
)
from src.kx.site_registry import SiteConflictError, SiteNotFoundError, SiteRegistryError
from src.kx.sites import find_site, load_kx_sites_config, resolve_website_domain
from src.mcp.report_queries import (
    CHANNEL_DEVICE_REPORT_DIMENSIONS,
    ORDER_REPORT_DIMENSIONS,
)

DATE_RANGE = ResolvedDateRange(
    start_date="2026-12-09",
    end_date="2026-12-09",
    label_start="2026-12-09",
    label_end="2026-12-09",
)


def _traffic(source, device, gmv, sessions, date="2026-12-09"):
    return {"date": date, "utm_source": source, "source": source,
            "device_type": device, "gmv": gmv, "sessions": sessions}


def _order(source, device, order_id, gmv, date="2026-12-09"):
    return {"date": date, "utm_source": source, "source": source,
            "device_type": device, "order_id": order_id, "gmv": gmv}


def test_row_to_kx_payload_maps_channel_device_row_with_order_ids():
    row = {
        "date": "2026-12-09",
        "utm_source": "google",
        "source": "google",
        "device_type": "mobile",
        "gmv": "12.50",
        "sessions": "3",
        "order_ids": ["WN1", "WN2"],
    }
    payload = row_to_kx_payload(row, property_id="352673114")
    assert payload == {
        "property_id": "352673114",
        "date": "2026-12-09",
        "utm_source": "google",
        "utm_medium": "",
        "utm_campaign": "",
        "utm_content": "",
        "device_type": "mobile",
        "device_os": "",
        "source": "google",
        "order_id": ["WN1", "WN2"],
        "gmv": "12.50",
        "sessions": "3",
    }


def test_row_to_kx_payload_without_orders_sends_empty_list():
    row = {"date": "2026-12-09", "utm_source": "bing", "device_type": "desktop",
           "sessions": "4"}
    payload = row_to_kx_payload(row, property_id="352673114")
    assert payload["order_id"] == []
    assert payload["device_type"] == "desktop"
    assert payload["gmv"] == "0.00"


def test_merge_channel_rows_splits_by_device_and_merges_source_case():
    traffic = [
        _traffic("google", "mobile", "100.00", "60"),
        _traffic("google", "desktop", "200.00", "30"),
        _traffic("google", "tablet", "0.00", "10"),
        _traffic("Moengage", "mobile", "0.00", "19"),
        _traffic("MoEngage", "mobile", "0.00", "11"),
    ]
    orders = [
        _order("google", "mobile", "WN1", "100.00"),
        _order("google", "desktop", "WN2", "200.00"),
        _order("google", "desktop", "WN2", "200.00"),
    ]
    rows = merge_channel_rows(traffic, orders)
    by_key = {(r["utm_source"], r["device_type"]): r for r in rows}

    assert len(rows) == 4
    assert by_key[("google", "mobile")]["sessions"] == "60"
    assert by_key[("google", "mobile")]["order_ids"] == ["WN1"]
    assert by_key[("google", "desktop")]["gmv"] == "200.00"
    assert by_key[("google", "desktop")]["order_ids"] == ["WN2"]
    assert by_key[("google", "tablet")]["order_ids"] == []
    assert by_key[("Moengage", "mobile")]["sessions"] == "30"


def test_merge_channel_rows_adds_orders_missing_from_traffic():
    rows = merge_channel_rows([], [_order("newsletter", "desktop", "WN9", "50.00")])
    assert rows == [
        {"date": "2026-12-09", "utm_source": "newsletter", "source": "newsletter",
         "device_type": "desktop", "gmv": "50.00", "sessions": "0",
         "order_ids": ["WN9"]},
    ]


@patch("src.kx.campaign_ga4.run_report_via_mcp")
def test_fetch_campaign_ga4_rows_queries_device_and_drops_missing_order_ids(mock_run):
    traffic = [_traffic("google", "mobile", "105.00", "40")]
    orders = [
        _order("google", "mobile", "WN1", "100.00"),
        _order("google", "mobile", "(not set)", "5.00"),
    ]
    mock_run.side_effect = [
        ("352673114", traffic, "INR"),
        ("352673114", orders, "INR"),
    ]

    rows = fetch_campaign_ga4_rows(DATE_RANGE, property_id="352673114")

    dims = [c.kwargs["dimensions"] for c in mock_run.call_args_list]
    assert dims == [list(CHANNEL_DEVICE_REPORT_DIMENSIONS), list(ORDER_REPORT_DIMENSIONS)]
    assert len(rows) == 1
    assert rows[0]["device_type"] == "mobile"
    assert rows[0]["order_ids"] == ["WN1"]
    assert rows[0]["gmv"] == "105.00"
    assert rows[0]["sessions"] == "40"


# ---- site mappings / active stores ----------------------------------------

TOKEN_A = "tokenAAAAAAAAAAAA"
TOKEN_B = "tokenBBBBBBBBBBBB"


def _write_config(path, sites):
    path.write_text(
        json.dumps(
            {
                "kx_api_base_url": "https://engine.example.com/api/post-action",
                "endpoint": "campaign-ga4",
                "sites": sites,
            }
        ),
        encoding="utf-8",
    )


@pytest.fixture
def sites_file(tmp_path, monkeypatch):
    path = tmp_path / "kx-sites.json"
    _write_config(
        path,
        [
            {
                "name": "Store A",
                "property_id": "111111111",
                "site_token": TOKEN_A,
                "site_url": "https://a.example.com",
                "active": True,
            },
            {
                "name": "Store B",
                "property_id": "222222222",
                "site_token": TOKEN_B,
                "site_url": "https://b.example.com",
                "active": False,
            },
        ],
    )
    monkeypatch.setattr(sites_module, "DEFAULT_SITES_PATH", path)
    return path


def test_load_defaults_active_true_and_site_url_optional(tmp_path):
    path = tmp_path / "kx-sites.json"
    _write_config(
        path, [{"name": "Legacy", "property_id": "1", "site_token": "tok-legacy"}]
    )
    site = load_kx_sites_config(path).sites[0]
    assert site.active is True
    assert site.site_url == ""


def test_load_rejects_non_boolean_active(tmp_path):
    path = tmp_path / "kx-sites.json"
    _write_config(
        path,
        [{"name": "X", "property_id": "1", "site_token": "tok-xxxx", "active": "no"}],
    )
    with pytest.raises(ValueError, match="active"):
        load_kx_sites_config(path)


def test_only_active_sites_are_selected_for_push(sites_file):
    config = load_kx_sites_config()
    assert [s.name for s in config.active_sites] == ["Store A"]
    assert [s.name for s in select_sites_to_push(config)] == ["Store A"]


def test_named_inactive_site_cannot_be_pushed(sites_file):
    config = load_kx_sites_config()
    with pytest.raises(ValueError, match="inactive"):
        select_sites_to_push(config, "store b")
    assert [s.name for s in select_sites_to_push(config, "STORE A")] == ["Store A"]


def test_push_fails_when_no_site_is_active(sites_file):
    site_registry.update_site("111111111", active=False)
    with pytest.raises(ValueError, match="No active sites"):
        select_sites_to_push(load_kx_sites_config())


def test_list_sites_masks_tokens(sites_file):
    listing = site_registry.list_sites()
    assert listing["endpoint"] == "campaign-ga4"
    assert [s["property_id"] for s in listing["sites"]] == ["111111111", "222222222"]
    assert TOKEN_A not in json.dumps(listing)
    assert listing["sites"][0]["site_token_masked"].startswith(TOKEN_A[:4])


def test_add_site_persists_and_keeps_other_settings(sites_file):
    saved = site_registry.add_site(
        name="Popular Shoe Mart",
        property_id="406331183",
        site_token="newTokenValue123",
        site_url="https://popularshoemart.uatkartmax.com/",
    )
    assert saved["active"] is True
    assert saved["site_url"] == "https://popularshoemart.uatkartmax.com"
    assert "newTokenValue123" not in json.dumps(saved)

    config = load_kx_sites_config()
    assert [s.property_id for s in config.sites] == ["111111111", "222222222", "406331183"]
    assert config.api_base_url == "https://engine.example.com/api/post-action"
    assert config.sites[2].site_token == "newTokenValue123"


def test_add_site_rejects_duplicate_property(sites_file):
    with pytest.raises(SiteConflictError):
        site_registry.add_site(
            name="Dup", property_id="111111111", site_token="dupToken123", site_url="https://d.example.com"
        )


@pytest.mark.parametrize(
    "kwargs",
    [
        {"name": " ", "property_id": "5", "site_token": "tokenOK123", "site_url": "https://x.example.com"},
        {"name": "N", "property_id": "abc", "site_token": "tokenOK123", "site_url": "https://x.example.com"},
        {"name": "N", "property_id": "5", "site_token": "bad token!", "site_url": "https://x.example.com"},
        {"name": "N", "property_id": "5", "site_token": "tokenOK123", "site_url": "ftp://x.example.com"},
        {"name": "N", "property_id": "5", "site_token": "tokenOK123", "site_url": "not a url"},
    ],
)
def test_add_site_validates_input(sites_file, kwargs):
    with pytest.raises(SiteRegistryError):
        site_registry.add_site(**kwargs)


def test_update_site_toggles_active_and_unknown_property_404(sites_file):
    assert site_registry.update_site("222222222", active=True)["active"] is True
    assert [s.name for s in load_kx_sites_config().active_sites] == ["Store A", "Store B"]
    with pytest.raises(SiteNotFoundError):
        site_registry.update_site("999999999", active=False)


def test_site_lookup_and_website_domain(sites_file):
    assert find_site("111111111").name == "Store A"
    assert find_site("000000000") is None
    assert resolve_website_domain("111111111") == "a.example.com"
    assert resolve_website_domain("000000000") is None
    # New mappings are visible immediately (no cache to invalidate).
    site_registry.add_site(
        name="New", property_id="333333333", site_token="newToken1234", site_url="https://n.example.com"
    )
    assert resolve_website_domain("333333333") == "n.example.com"


def test_website_domain_is_none_when_config_is_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(sites_module, "DEFAULT_SITES_PATH", tmp_path / "missing.json")
    assert resolve_website_domain("111111111") is None


def _client():
    app = FastAPI()
    app.include_router(sites_router)
    user = {"email": "tester@example.com", "name": "Tester", "created_at": None}
    app.dependency_overrides[require_user_api] = lambda: user
    app.dependency_overrides[require_user_page] = lambda: user
    return TestClient(app)


def test_api_lists_masks_and_updates(sites_file):
    client = _client()
    listing = client.get("/api/kx-sites")
    assert listing.status_code == 200
    assert TOKEN_A not in listing.text

    created = client.post(
        "/api/kx-sites",
        json={
            "name": "Popular Shoe Mart",
            "property_id": "406331183",
            "site_token": "newTokenValue123",
            "site_url": "https://popularshoemart.uatkartmax.com/",
        },
    )
    assert created.status_code == 201
    assert "newTokenValue123" not in created.text

    patched = client.patch("/api/kx-sites/406331183", json={"active": False})
    assert patched.status_code == 200
    assert patched.json()["active"] is False


def test_api_error_codes(sites_file):
    client = _client()
    body = {"name": "Dup", "property_id": "111111111", "site_token": "dupToken123", "site_url": "https://d.example.com"}
    assert client.post("/api/kx-sites", json=body).status_code == 409
    assert client.post("/api/kx-sites", json={**body, "property_id": "x"}).status_code == 422
    assert client.patch("/api/kx-sites/999999999", json={"active": True}).status_code == 404


def test_api_reports_missing_config(tmp_path, monkeypatch):
    monkeypatch.setattr(sites_module, "DEFAULT_SITES_PATH", tmp_path / "missing.json")
    assert _client().get("/api/kx-sites").status_code == 503


def test_sites_page_is_served():
    response = _client().get("/sites")
    assert response.status_code == 200
    assert "Site mappings" in response.text
