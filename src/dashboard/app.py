from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from src.api.router import api_v1_router
from src.config.app_profile import is_dashboard_enabled, is_ops_console_enabled
from src.ops_console.routes import register_ops_console_routes
from src.dashboard.auth import (
    html_page,
    require_user_api,
    require_user_page,
    router as auth_router,
)
from src.dashboard.channel_service import get_channel_dashboard
from src.dashboard.events_service import get_events_view
from src.dashboard.repository import (
    StoreError,
    get_store_range,
    list_reports,
    list_stores_payload,
    load_report,
    resolve_store,
)
from src.kx import site_registry
from src.kx.site_registry import SiteConflictError, SiteNotFoundError, SiteRegistryError

STATIC_DIR = Path(__file__).resolve().parent / "static"

# Site mappings: GA4 property ID <> KX site token <> site URL. Tokens are only returned masked.
sites_router = APIRouter()

_DATE = r"^\d{4}-\d{2}-\d{2}$"
_PROPERTY = r"^\d{1,12}$"


class SiteCreate(BaseModel):
    name: str = Field(max_length=200)
    property_id: str = Field(max_length=32)
    site_token: str = Field(max_length=256)
    site_url: str = Field(max_length=2048)
    active: bool = True


class SiteUpdate(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    site_url: str | None = Field(default=None, max_length=2048)
    site_token: str | None = Field(default=None, max_length=256)
    active: bool | None = None


def _http_error(exc: Exception) -> HTTPException:
    if isinstance(exc, SiteNotFoundError):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, SiteConflictError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, SiteRegistryError):
        return HTTPException(status_code=422, detail=str(exc))
    if isinstance(exc, FileNotFoundError):
        return HTTPException(status_code=503, detail=str(exc))
    return HTTPException(status_code=500, detail="Could not read the site mappings.")


@sites_router.get("/sites", dependencies=[Depends(require_user_page)])
def sites_page():
    return html_page(STATIC_DIR / "sites.html")


@sites_router.get("/api/kx-sites", dependencies=[Depends(require_user_api)])
def api_list_sites():
    try:
        return site_registry.list_sites()
    except (SiteRegistryError, OSError, ValueError) as exc:
        raise _http_error(exc) from exc


@sites_router.post("/api/kx-sites", status_code=201, dependencies=[Depends(require_user_api)])
def api_add_site(body: SiteCreate):
    try:
        return site_registry.add_site(**body.model_dump())
    except (SiteRegistryError, OSError, ValueError) as exc:
        raise _http_error(exc) from exc


@sites_router.patch("/api/kx-sites/{property_id}", dependencies=[Depends(require_user_api)])
def api_update_site(property_id: str, body: SiteUpdate):
    try:
        return site_registry.update_site(
            property_id, **body.model_dump(exclude_unset=True)
        )
    except (SiteRegistryError, OSError, ValueError) as exc:
        raise _http_error(exc) from exc


def _store_or_400(property_id: str | None) -> str:
    try:
        return resolve_store(property_id)["property_id"]
    except StoreError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def _register_dashboard_routes(application: FastAPI) -> None:
    # Every dashboard page / data route below requires a signed-in user.
    # Only /login, /api/auth/* and /static (no data) are public.
    application.include_router(auth_router)
    application.include_router(sites_router)

    @application.get("/api/stores", dependencies=[Depends(require_user_api)])
    def api_stores():
        return list_stores_payload()

    @application.get("/api/range", dependencies=[Depends(require_user_api)])
    def api_available_range(
        property_id: str | None = Query(None, pattern=_PROPERTY),
    ):
        try:
            return get_store_range(property_id)
        except StoreError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.get("/api/dashboard", dependencies=[Depends(require_user_api)])
    def api_dashboard(
        start_date: str = Query(..., pattern=_DATE),
        end_date: str = Query(..., pattern=_DATE),
        property_id: str | None = Query(None, pattern=_PROPERTY),
    ):
        resolved = _store_or_400(property_id)
        try:
            return get_channel_dashboard(start_date, end_date, resolved)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @application.get("/api/events", dependencies=[Depends(require_user_api)])
    def api_events(
        start_date: str = Query(..., pattern=_DATE),
        end_date: str = Query(..., pattern=_DATE),
        search: str = Query("", min_length=0, max_length=128),
        property_id: str | None = Query(None, pattern=_PROPERTY),
    ):
        resolved = _store_or_400(property_id)
        try:
            return get_events_view(
                start_date, end_date, search=search, property_id=resolved
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @application.get("/events", dependencies=[Depends(require_user_page)])
    def events_page():
        return html_page(STATIC_DIR / "events.html")

    @application.get("/api/reports", dependencies=[Depends(require_user_api)])
    def api_list_reports():
        return {"reports": list_reports()}

    @application.get("/api/reports/{filename}", dependencies=[Depends(require_user_api)])
    def api_get_report(filename: str):
        try:
            return load_report(filename)
        except FileNotFoundError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @application.get("/", dependencies=[Depends(require_user_page)])
    def index():
        return html_page(STATIC_DIR / "index.html")

    application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def create_app() -> FastAPI:
    application = FastAPI(title="KartmaX GA4 Report Viewer", version="0.4.0")
    application.include_router(api_v1_router)
    if is_dashboard_enabled():
        _register_dashboard_routes(application)
    if is_ops_console_enabled():
        register_ops_console_routes(application)
    return application


app = create_app()
