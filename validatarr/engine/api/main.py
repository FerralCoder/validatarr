"""FastAPI app: the engine's local HTTP API, and the GUI it serves from
the same process (docs/design/architecture.md).

Every *data* route requires either the shared local token or a valid
login session (docs/design/security.md §1a) — enforced once, at the
router level, via `protected` below, so no individual route can forget
it. A real login gate, replacing the previous "/setup is unprotected,
same as /" stopgap: a browser gets a session cookie from `/auth/login`,
which (unlike a custom header) survives plain `<a href>`/`<form>`
navigation with no JS involved; the MCP server keeps using the token
header exactly as before. Two exceptions remain, and why each is still
safe:

- `GET /` — branches between the first-run password form, the login
  form, the setup page, and the dashboard, so it has to be reachable
  before any of those exist yet. The dashboard branch still embeds the
  local token for htmx, exactly as before; the unauthenticated branches
  (password/login forms) carry no real data.
- `GET /static/*` — the vendored htmx.min.js has to load via a plain
  `<script src=...>` tag before htmx exists to attach anything.  A
  public, non-sensitive asset file.

Everything else — every `/api/*` route, the setup page, and the
`/gui/*` fragment routes — stays behind the token-or-session check.
`/auth/*` routes are themselves unprotected (you can't log in while
already required to be logged in), but `/auth/set-password` is
self-closing (403s once a password exists) and both login routes are
rate-limited per client IP.

Also enforces the Origin/Referer check promised, but never
implemented, in docs/design/security.md §1: any state-changing request
carrying an `Origin`/`Referer` that doesn't match the engine's own
origin is rejected, independent of the token/session check. A request
with neither header (a non-browser client, e.g. the MCP server) is
unaffected — this specifically defends against a browser acting on
behalf of a hostile page, not against other kinds of clients.

This is the thin-slice API layer per docs/design/testing-ci.md's "First
prototype's scope": enough to actually start a job and watch it finish
end to end, not the full route set sketched in docs/design/
engine-design.md yet (folders CRUD, held files, the arr read-only
passthrough, and SSE log streaming are none of them wired up here
yet). The one write operation that *is* wired up — Sonarr/Radarr
manual import — follows the preview/confirm-token pattern from
docs/design/mcp-tools.md rather than a generic passthrough, per
engine-design.md's explicit call-out that writes need their own
confirmable endpoints.
"""

from __future__ import annotations

import secrets
import threading
from pathlib import Path
from urllib.parse import urlsplit

import httpx2
from fastapi import APIRouter, Depends, FastAPI, Form, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from validatarr.engine import auth, manual_import, paths, scan, state
from validatarr.engine.clients.jellyfin import JellyfinClient
from validatarr.engine.clients.radarr import RadarrClient
from validatarr.engine.clients.sonarr import SonarrClient
from validatarr.engine.config import AppConfig, ServiceConfig, save_config
from validatarr.engine.job_queue import run_job
from validatarr.engine.models import Job, JobStatus
from validatarr.engine.sessions import SESSION_EXPIRY, LoginLockout, SessionStore

_GUI_DIR = Path(__file__).parent.parent / "gui"
_SESSION_COOKIE_NAME = "validatarr_session"


class JobIn(BaseModel):
    folder: str


class ImportPreviewIn(BaseModel):
    folder: str


class ImportConfirmIn(BaseModel):
    token: str
    import_mode: str = "move"


def _authenticated_dependency(config: AppConfig, session_store: SessionStore):
    # Reads config.engine.local_token live on every call, rather than
    # capturing it once — /setup/regenerate-token changes it without a
    # restart, and a stale captured value would silently keep accepting
    # the old (just-regenerated-away) token until the process restarted.
    async def _verify(
        request: Request,
        x_validatarr_token: str | None = Header(default=None),
    ) -> None:
        expected_token = config.engine.local_token or ""
        if expected_token and x_validatarr_token == expected_token:
            return
        if session_store.validate(request.cookies.get(_SESSION_COOKIE_NAME)):
            return
        raise HTTPException(status_code=401, detail="authentication required")

    return _verify


def _set_session_cookie(response: Response, request: Request, session_id: str) -> None:
    response.set_cookie(
        _SESSION_COOKIE_NAME,
        session_id,
        httponly=True,
        samesite="lax",
        secure=request.url.scheme == "https",
        max_age=int(SESSION_EXPIRY.total_seconds()),
    )


def create_app(
    config: AppConfig,
    base_dir: Path | None = None,
    ffmpeg_path: str = "ffmpeg",
    ffprobe_path: str = "ffprobe",
    config_path: Path | None = None,
    sonarr_transport: httpx2.AsyncBaseTransport | None = None,
    radarr_transport: httpx2.AsyncBaseTransport | None = None,
    jellyfin_transport: httpx2.AsyncBaseTransport | None = None,
) -> FastAPI:
    app = FastAPI(title="Validatarr Engine")
    templates = Jinja2Templates(directory=str(_GUI_DIR / "templates"))
    app.mount("/static", StaticFiles(directory=str(_GUI_DIR / "static")), name="static")

    session_store = SessionStore()
    login_lockout = LoginLockout()
    auth_dependency = _authenticated_dependency(config, session_store)
    protected = APIRouter(dependencies=[Depends(auth_dependency)])

    _STATE_CHANGING_METHODS = {"POST", "PUT", "PATCH", "DELETE"}

    @app.middleware("http")
    async def _check_origin(request: Request, call_next):  # type: ignore[no-untyped-def]
        if request.method in _STATE_CHANGING_METHODS:
            origin = request.headers.get("origin") or request.headers.get("referer")
            if origin is not None:
                # Compare parsed scheme+host+port, not a raw string
                # prefix — "http://testserver.evil.com".startswith(
                # "http://testserver") is true, so a naive prefix check
                # would let a look-alike host through.
                actual = urlsplit(origin)
                if (actual.scheme, actual.netloc) != (request.url.scheme, request.url.netloc):
                    return HTMLResponse("origin mismatch", status_code=403)
        return await call_next(request)

    # --- unprotected: GET / branches between whichever of the first-run
    # password form, login form, setup page, or dashboard currently
    # applies; /static is the other bootstrap exception, explained
    # above. ------------------------------------------------------------

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request) -> HTMLResponse:
        if not config.engine.auth_password_hash:
            return templates.TemplateResponse(request, "setup_password.html", {"errors": []})
        if not session_store.validate(request.cookies.get(_SESSION_COOKIE_NAME)):
            return templates.TemplateResponse(request, "login.html", {"errors": []})
        if not config.is_fully_configured():
            return RedirectResponse(url="/setup", status_code=303)
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "local_token": config.engine.local_token or "",
                "fully_configured": True,
            },
        )

    # --- /auth/*: login/logout/first-run password set-up. Unprotected
    # by design (you can't require a session to create the session),
    # but /auth/set-password is self-closing and both password-checking
    # routes are rate-limited per client IP. ---------------------------

    @app.post("/auth/set-password", response_class=HTMLResponse)
    async def set_password(request: Request, password: str = Form("")) -> Response:
        if config.engine.auth_password_hash:
            raise HTTPException(status_code=403, detail="admin password already set")
        if not password:
            return templates.TemplateResponse(
                request,
                "setup_password.html",
                {"errors": ["A password is required."]},
                status_code=400,
            )
        config.engine.auth_password_hash = auth.hash_password(password)
        save_config(config, config_path)
        response = RedirectResponse(url="/", status_code=303)
        _set_session_cookie(response, request, session_store.create())
        return response

    @app.post("/auth/login", response_class=HTMLResponse)
    async def login(request: Request, password: str = Form("")) -> Response:
        client_key = request.client.host if request.client else "unknown"
        if login_lockout.is_locked(client_key):
            return templates.TemplateResponse(
                request,
                "login.html",
                {"errors": ["Too many attempts. Try again in a minute."]},
                status_code=429,
            )
        stored_hash = config.engine.auth_password_hash or ""
        if not stored_hash or not auth.verify_password(password, stored_hash):
            login_lockout.record_failure(client_key)
            return templates.TemplateResponse(
                request, "login.html", {"errors": ["Incorrect password."]}, status_code=401
            )
        login_lockout.record_success(client_key)
        if auth.needs_rehash(stored_hash):
            config.engine.auth_password_hash = auth.hash_password(password)
            save_config(config, config_path)
        response = RedirectResponse(url="/", status_code=303)
        _set_session_cookie(response, request, session_store.create())
        return response

    @app.post("/auth/logout")
    async def logout(request: Request) -> Response:
        session_store.drop(request.cookies.get(_SESSION_COOKIE_NAME))
        response = RedirectResponse(url="/", status_code=303)
        response.delete_cookie(_SESSION_COOKIE_NAME)
        return response

    # --- protected: everything that touches real data -----------------

    @protected.get("/api/status")
    async def get_status() -> dict:
        return {"status": "ok", "version": "0.1.0"}

    @protected.get("/api/config")
    async def get_config() -> dict:
        return config.masked()

    # --- setup/settings page: now genuinely protected — a session
    # cookie (unlike the token header) survives plain browser navigation
    # and form submission, so there's no longer a reason to carve this
    # out as an exception. --------------------------------------------

    @protected.get("/setup", response_class=HTMLResponse)
    async def setup_form(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "setup.html",
            {"config": config, "local_token": config.engine.local_token or "", "errors": []},
        )

    @protected.post("/setup", response_class=HTMLResponse)
    async def setup_save(
        request: Request,
        jellyfin_enabled: bool = Form(False),
        jellyfin_url: str = Form(""),
        jellyfin_api_key: str = Form(""),
        sonarr_enabled: bool = Form(False),
        sonarr_url: str = Form(""),
        sonarr_api_key: str = Form(""),
        radarr_enabled: bool = Form(False),
        radarr_url: str = Form(""),
        radarr_api_key: str = Form(""),
        staging_path: str = Form(""),
        ffmpeg_path_override: str = Form("", alias="ffmpeg_path"),
        ffprobe_path_override: str = Form("", alias="ffprobe_path"),
        current_password: str = Form(""),
        new_password: str = Form(""),
    ) -> HTMLResponse:
        errors = []
        if not (jellyfin_enabled and jellyfin_url and jellyfin_api_key):
            errors.append("Jellyfin must be enabled, with a URL and API key, to continue.")
        if not staging_path:
            errors.append("A staging area path is required.")
        if new_password and not auth.verify_password(
            current_password, config.engine.auth_password_hash or ""
        ):
            errors.append("Current password is incorrect.")
        if errors:
            return templates.TemplateResponse(
                request,
                "setup.html",
                {
                    "config": config,
                    "local_token": config.engine.local_token or "",
                    "errors": errors,
                },
                status_code=400,
            )

        config.jellyfin.enabled = jellyfin_enabled
        config.jellyfin.url = jellyfin_url
        config.jellyfin.api_key = jellyfin_api_key
        config.sonarr.enabled = sonarr_enabled
        config.sonarr.url = sonarr_url
        config.sonarr.api_key = sonarr_api_key
        config.radarr.enabled = radarr_enabled
        config.radarr.url = radarr_url
        config.radarr.api_key = radarr_api_key
        config.engine.staging_path = staging_path
        config.engine.ffmpeg_path = ffmpeg_path_override or None
        config.engine.ffprobe_path = ffprobe_path_override or None
        if new_password:
            config.engine.auth_password_hash = auth.hash_password(new_password)
        save_config(config, config_path)

        return templates.TemplateResponse(
            request,
            "setup.html",
            {"config": config, "local_token": config.engine.local_token or "", "errors": []},
        )

    @protected.post("/setup/regenerate-token", response_class=HTMLResponse)
    async def regenerate_token(request: Request) -> HTMLResponse:
        config.engine.local_token = secrets.token_urlsafe(32)
        save_config(config, config_path)
        return templates.TemplateResponse(
            request,
            "setup.html",
            {"config": config, "local_token": config.engine.local_token or "", "errors": []},
        )

    async def _active_service_roots() -> list[str]:
        """The path-allowlist's source of truth: every currently active
        (`enabled and is_configured()`) service's own root/library
        paths, fetched live rather than cached — same reasoning as the
        token being read live in `_authenticated_dependency` above.
        """
        roots: list[str] = []
        if config.sonarr.is_active():
            async with httpx2.AsyncClient(transport=sonarr_transport) as http_client:
                client = SonarrClient(config.sonarr.url, config.sonarr.api_key, http_client)
                roots.extend(await client.get_root_folders())
        if config.radarr.is_active():
            async with httpx2.AsyncClient(transport=radarr_transport) as http_client:
                client = RadarrClient(config.radarr.url, config.radarr.api_key, http_client)
                roots.extend(await client.get_root_folders())
        if config.jellyfin.is_active():
            async with httpx2.AsyncClient(transport=jellyfin_transport) as http_client:
                client = JellyfinClient(config.jellyfin.url, config.jellyfin.api_key, http_client)
                roots.extend(await client.get_library_paths())
        return roots

    @protected.post("/api/jobs", status_code=201)
    async def create_job(job_in: JobIn) -> dict:
        allowed_roots = await _active_service_roots()
        job = Job.new(folder=job_in.folder)
        try:
            job.entries = scan.build_plan(
                job_in.folder,
                config,
                base_dir,
                ffprobe_path=ffprobe_path,
                allowed_roots=allowed_roots,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        state.save_job(job, base_dir)
        return job.model_dump(mode="json")

    @protected.get("/api/jobs")
    async def list_jobs() -> list[dict]:
        jobs = []
        for job_id in state.list_job_ids(base_dir):
            job = state.load_job(job_id, base_dir)
            if job is not None:
                jobs.append(job.model_dump(mode="json"))
        return jobs

    @protected.get("/api/jobs/{job_id}")
    async def get_job(job_id: str) -> dict:
        job = state.load_job(job_id, base_dir)
        if job is None:
            raise HTTPException(status_code=404, detail="job not found")
        return job.model_dump(mode="json")

    @protected.post("/api/jobs/{job_id}/start")
    async def start_job(job_id: str) -> dict:
        job = state.load_job(job_id, base_dir)
        if job is None:
            raise HTTPException(status_code=404, detail="job not found")
        # A real background thread, not blocking the request — a
        # simple mechanism appropriate for a thin-slice prototype, not
        # yet the fuller job_queue design in engine-design.md.
        thread = threading.Thread(
            target=run_job,
            args=(job, base_dir, ffmpeg_path, ffprobe_path),
            daemon=True,
        )
        thread.start()
        return {"started": True}

    @protected.post("/api/jobs/{job_id}/cancel")
    async def cancel_job(job_id: str) -> dict:
        job = state.load_job(job_id, base_dir)
        if job is None:
            raise HTTPException(status_code=404, detail="job not found")
        job.status = JobStatus.CANCELLED
        state.save_job(job, base_dir)
        return {"cancelled": True}

    # --- Sonarr/Radarr manual import: preview/confirm, never a generic
    # write passthrough (engine-design.md). Identical route shape for
    # both services (confirmed live: Radarr's manual-import path works
    # the same way as Sonarr's — service-integration.md), registered
    # once per service rather than duplicated inline.

    def _register_import_routes(
        prefix: str,
        service_config: ServiceConfig,
        client_cls: type[SonarrClient] | type[RadarrClient],
        transport: httpx2.AsyncBaseTransport | None,
    ) -> None:
        @protected.post(f"/api/{prefix}/import/preview")
        async def import_preview(payload: ImportPreviewIn) -> dict:
            if not service_config.is_configured():
                raise HTTPException(status_code=400, detail=f"{prefix} is not configured")
            # The path-allowlist for this sink is just the configured
            # staging area, not the *arr root-folder union build_plan
            # uses — a manual-import folder is always a staging drop
            # point, never a library path (docs/design/security.md 1a).
            staging_roots = [config.engine.staging_path] if config.engine.staging_path else []
            try:
                paths.resolve_within(payload.folder, staging_roots)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
            async with httpx2.AsyncClient(transport=transport) as http_client:
                client = client_cls(service_config.url, service_config.api_key, http_client)
                preview = await manual_import.preview_import(client, payload.folder)
            return preview.model_dump(mode="json")

        @protected.post(f"/api/{prefix}/import/confirm")
        async def import_confirm(payload: ImportConfirmIn) -> dict:
            if not service_config.is_configured():
                raise HTTPException(status_code=400, detail=f"{prefix} is not configured")
            async with httpx2.AsyncClient(transport=transport) as http_client:
                client = client_cls(service_config.url, service_config.api_key, http_client)
                try:
                    return await manual_import.confirm_import(
                        client, payload.token, import_mode=payload.import_mode
                    )
                except manual_import.ImportTokenError as exc:
                    raise HTTPException(status_code=404, detail=str(exc)) from exc

    _register_import_routes("sonarr", config.sonarr, SonarrClient, sonarr_transport)
    _register_import_routes("radarr", config.radarr, RadarrClient, radarr_transport)

    @protected.get("/gui/jobs", response_class=HTMLResponse)
    async def gui_jobs_fragment(request: Request) -> HTMLResponse:
        jobs = []
        for job_id in state.list_job_ids(base_dir):
            job = state.load_job(job_id, base_dir)
            if job is not None:
                jobs.append(job.model_dump(mode="json"))
        return templates.TemplateResponse(request, "jobs_fragment.html", {"jobs": jobs})

    app.include_router(protected)
    return app
