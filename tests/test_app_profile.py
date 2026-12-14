from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from src.config.app_profile import is_ops_console_enabled
from src.dashboard import auth
from src.dashboard.app import create_app


def test_production_profile_hides_legacy_routes():
    with patch("src.dashboard.app.is_dashboard_enabled", return_value=False):
        with patch("src.dashboard.app.is_ops_console_enabled", return_value=False):
            prod = create_app()
    client = TestClient(prod)
    assert client.get("/").status_code == 404
    assert client.get("/api/dashboard").status_code == 404
    assert client.get("/api/events").status_code == 404
    assert client.get("/api/reports").status_code == 404
    assert client.get("/login").status_code == 404
    assert client.get("/api/stores").status_code == 404


def test_development_profile_serves_dashboard():
    with patch("src.dashboard.app.is_dashboard_enabled", return_value=True):
        with patch("src.dashboard.app.is_ops_console_enabled", return_value=False):
            dev = create_app()
    client = TestClient(dev)
    # Signed out: the dashboard sends you to the login page, which is public.
    home = client.get("/", follow_redirects=False)
    assert home.status_code == 307
    assert home.headers["location"].startswith("/login")
    assert client.get("/login").status_code == 200


def test_v1_api_available_in_production_profile():
    with patch("src.dashboard.app.is_dashboard_enabled", return_value=False):
        with patch("src.dashboard.app.is_ops_console_enabled", return_value=False):
            prod = create_app()
    client = TestClient(prod)
    assert client.get("/api/v1/health").status_code == 401


def test_ops_console_hidden_by_default():
    with patch("src.dashboard.app.is_ops_console_enabled", return_value=False):
        app = create_app()
    client = TestClient(app)
    assert client.get("/ops").status_code == 404


def test_ops_console_served_when_enabled():
    with patch("src.dashboard.app.is_dashboard_enabled", return_value=False):
        with patch("src.dashboard.app.is_ops_console_enabled", return_value=True):
            app = create_app()
    client = TestClient(app)
    assert client.get("/ops").status_code == 200
    assert "Ops Console" in client.get("/ops").text
    static = client.get("/ops/static/ops.js")
    assert static.status_code == 200
    assert "KartmaX GA4 Ops Console" in static.text


def test_is_ops_console_enabled_env():
    with patch.dict("os.environ", {"ENABLE_OPS_CONSOLE": "true"}, clear=False):
        assert is_ops_console_enabled() is True
    with patch.dict("os.environ", {"ENABLE_OPS_CONSOLE": "false"}, clear=False):
        assert is_ops_console_enabled() is False


# ---- dashboard login and per-store access ----------------------------------

EMAIL = "owner@example.com"
PASSWORD = "correct-horse-battery"

STORES = [
    {"name": "William Penn", "property_id": "352673114", "site_url": "https://www.williampenn.net"},
    {"name": "Popular Shoe Mart", "property_id": "406331183", "site_url": "https://popularshoemart.uatkartmax.com"},
]


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(auth, "USERS_PATH", tmp_path / "users.json")
    monkeypatch.setattr(auth, "SESSION_KEY_PATH", tmp_path / "session.key")
    monkeypatch.setattr(auth, "_PBKDF2_ITERATIONS", 1000)  # keep tests fast
    monkeypatch.delenv("DASHBOARD_SESSION_SECRET", raising=False)
    monkeypatch.delenv("DASHBOARD_COOKIE_SECURE", raising=False)
    auth._FAILURES.clear()
    auth._dummy_hash.cache_clear()
    auth._secret_from_file.cache_clear()
    with patch("src.dashboard.app.is_dashboard_enabled", return_value=True):
        with patch("src.dashboard.app.is_ops_console_enabled", return_value=False):
            application = create_app()
    return TestClient(application)


@pytest.fixture
def user(client):
    return auth.add_user(EMAIL, "Owner", PASSWORD)


def _login(client, email=EMAIL, password=PASSWORD, **extra):
    return client.post("/api/auth/login", json={"email": email, "password": password, **extra})


# ---- users / hashing -------------------------------------------------------------


def test_password_is_hashed_not_stored(user):
    raw = auth.USERS_PATH.read_text(encoding="utf-8")
    assert PASSWORD not in raw
    assert "pbkdf2_sha256$" in raw


def test_verify_password():
    stored = auth.hash_password("s3cret-pass")
    assert auth.verify_password("s3cret-pass", stored)
    assert not auth.verify_password("wrong", stored)
    assert not auth.verify_password("s3cret-pass", "garbage")


def test_add_user_validates_and_upserts(client):
    with pytest.raises(auth.AuthError):
        auth.add_user("not-an-email", "X", PASSWORD)
    with pytest.raises(auth.AuthError):
        auth.add_user(EMAIL, "", PASSWORD)
    with pytest.raises(auth.AuthError):
        auth.add_user(EMAIL, "Owner", "short")

    auth.add_user("Owner@Example.com", "Owner", PASSWORD)
    auth.add_user(EMAIL, "Owner Renamed", "another-password")  # same email: reset
    users = auth.list_users()
    assert len(users) == 1
    assert users[0]["email"] == EMAIL and users[0]["name"] == "Owner Renamed"
    assert auth.authenticate(EMAIL, "another-password")
    assert auth.authenticate(EMAIL, PASSWORD) is None


# ---- login / logout --------------------------------------------------------------


def test_login_sets_httponly_cookie_and_opens_dashboard(client, user):
    response = _login(client)
    assert response.status_code == 200
    assert response.json()["user"]["email"] == EMAIL
    cookie = response.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie

    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["user"]["name"] == "Owner"
    assert client.get("/", follow_redirects=False).status_code == 200


def test_login_email_is_case_insensitive(client, user):
    assert _login(client, email="OWNER@Example.com").status_code == 200


def test_wrong_password_and_unknown_user_get_the_same_error(client, user):
    wrong = _login(client, password="nope-nope-nope")
    unknown = _login(client, email="ghost@example.com")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert "set-cookie" not in wrong.headers


def test_login_locks_out_after_repeated_failures(client, user):
    for _ in range(5):
        assert _login(client, password="bad-password").status_code == 401
    assert _login(client, password="bad-password").status_code == 429
    # Even the right password is refused while locked out.
    assert _login(client).status_code == 429


def test_logout_ends_the_session(client, user):
    _login(client)
    assert client.post("/api/auth/logout").status_code == 200
    client.cookies.clear()
    assert client.get("/api/auth/me").status_code == 401


def test_removed_user_session_stops_working(client, user):
    _login(client)
    assert client.get("/api/auth/me").status_code == 200
    assert auth.remove_user(EMAIL)
    assert client.get("/api/auth/me").status_code == 401


def test_tampered_cookie_is_rejected(client, user):
    _login(client)
    good = client.cookies.get(auth.COOKIE_NAME)
    client.cookies.clear()

    client.cookies.set(auth.COOKIE_NAME, "not.a.jwt")
    assert client.get("/api/auth/me").status_code == 401

    # A validly formatted token signed with a different key is also refused.
    client.cookies.clear()
    forged = good[:-4] + ("AAAA" if not good.endswith("AAAA") else "BBBB")
    client.cookies.set(auth.COOKIE_NAME, forged)
    assert client.get("/api/auth/me").status_code == 401


# ---- protection ------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/", "/events", "/sites"])
def test_pages_redirect_to_login_when_signed_out(client, path):
    response = client.get(path, follow_redirects=False)
    assert response.status_code == 307
    assert response.headers["location"] == f"/login?next={path.replace('/', '%2F')}"


@pytest.mark.parametrize(
    "path",
    [
        "/api/stores",
        "/api/range",
        "/api/dashboard?start_date=2026-12-01&end_date=2026-12-02",
        "/api/events?start_date=2026-12-01&end_date=2026-12-02",
        "/api/reports",
        "/api/kx-sites",
        "/api/auth/me",
    ],
)
def test_api_returns_401_when_signed_out(client, path):
    assert client.get(path).status_code == 401


def test_login_page_and_static_assets_are_public(client):
    assert client.get("/login").status_code == 200
    assert client.get("/static/ga4-theme.css").status_code == 200


def test_signed_in_user_is_sent_away_from_login(client, user):
    _login(client)
    response = client.get("/login?next=/events", follow_redirects=False)
    assert response.status_code == 303
    assert response.headers["location"] == "/events"


@pytest.mark.parametrize(
    "target", ["https://evil.example.com", "//evil.example.com", "/\\evil.example.com", "/login", ""]
)
def test_next_cannot_redirect_off_site(client, user, target):
    assert _login(client, next=target).json()["next"] == "/"


def test_next_keeps_same_site_path(client, user):
    assert _login(client, next="/events?x=1").json()["next"] == "/events?x=1"


# ---- stores ----------------------------------------------------------------------


def test_stores_lists_only_active_stores(client, user):
    _login(client)
    with patch("src.dashboard.repository.list_active_stores", return_value=STORES):
        body = client.get("/api/stores").json()
    assert [s["property_id"] for s in body["stores"]] == ["352673114", "406331183"]
    assert body["default_property_id"] == "352673114"
    assert "site_token" not in client.get("/api/stores").text


def test_events_are_fetched_for_the_selected_store(client, user):
    _login(client)
    payload = {"property_id": "406331183", "summary": [], "daily": [], "currency": "INR"}
    params = {"start_date": "2026-12-01", "end_date": "2026-12-02", "property_id": "406331183"}
    with patch("src.dashboard.repository.list_active_stores", return_value=STORES):
        with patch("src.dashboard.events_service.fetch_events_by_name", return_value=payload) as fetch:
            assert client.get("/api/events", params=params).status_code == 200
    assert fetch.call_args.kwargs["property_id"] == "406331183"


def test_channel_dashboard_is_fetched_for_the_selected_store(client, user):
    _login(client)
    params = {"start_date": "2026-12-01", "end_date": "2026-12-02", "property_id": "406331183"}
    result = {"property_id": "406331183", "gmv_by_channel": [], "sessions_by_channel": []}
    with patch("src.dashboard.repository.list_active_stores", return_value=STORES):
        with patch("src.dashboard.app.get_channel_dashboard", return_value=result) as fetch:
            assert client.get("/api/dashboard", params=params).status_code == 200
    assert fetch.call_args.args[2] == "406331183"


def test_inactive_or_unknown_store_is_rejected(client, user):
    _login(client)
    params = {"start_date": "2026-12-01", "end_date": "2026-12-02", "property_id": "999999999"}
    with patch("src.dashboard.repository.list_active_stores", return_value=STORES):
        with patch("src.dashboard.events_service.fetch_events_by_name") as fetch:
            assert client.get("/api/events", params=params).status_code == 400
            assert client.get("/api/dashboard", params=params).status_code == 400
            assert client.get("/api/range", params={"property_id": "999999999"}).status_code == 400
        fetch.assert_not_called()


def test_property_id_must_be_numeric(client, user):
    _login(client)
    params = {"start_date": "2026-12-01", "end_date": "2026-12-02", "property_id": "1;DROP"}
    assert client.get("/api/events", params=params).status_code == 422


def test_no_active_stores_is_a_clear_error(client, user):
    _login(client)
    params = {"start_date": "2026-12-01", "end_date": "2026-12-02"}
    with patch("src.dashboard.repository.list_active_stores", return_value=[]):
        response = client.get("/api/events", params=params)
    assert response.status_code == 400
    assert "No active stores" in response.json()["detail"]


def test_range_for_store_without_exports_defaults_to_last_week(client, user):
    _login(client)
    empty = {"property_id": None, "min_date": None, "max_date": None, "default_start": None, "default_end": None}
    with patch("src.dashboard.repository.list_active_stores", return_value=STORES):
        with patch("src.dashboard.repository.get_available_range", return_value=empty) as rng:
            body = client.get("/api/range", params={"property_id": "406331183"}).json()
    rng.assert_called_once_with("406331183")
    assert body["property_id"] == "406331183"
    assert body["default_start"] < body["default_end"]
