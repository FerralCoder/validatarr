"""FastAPI app: the engine's local HTTP API, and the GUI it serves from
the same process (docs/design/architecture.md).

Every *data* route requires the shared local token (docs/design/
security.md) — enforced once, at the router level, via `_protected`
below, so no individual route can forget it. A few deliberate
exceptions, and why each is still safe:

- `GET /` — serves the page shell with the token embedded in it. This
  has to be reachable *without* already knowing the token, or nothing
  could ever bootstrap. It's safe because the browser's same-origin
  policy stops a cross-origin page's JavaScript from *reading* this
  response even though the request itself can be sent — the token
  can't actually be exfiltrated this way, provided this app never adds
  permissive CORS headers (it doesn't). The page itself carries no data
  beyond the token.
- `GET /static/*` — the vendored htmx.min.js has to load via a plain
  `<script src=...>` tag before htmx exists to attach the token header
  to anything. It's a public, non-sensitive asset file.
- `GET|POST /setup` and `POST /setup/regenerate-token` — the
  setup/settings page. A plain `<a href>`/`<form method=post>` can't
  carry a custom header at all (only htmx-issued requests can, via
  `hx-headers`), so a header-based dependency would make this
  unreachable by ordinary navigation rather than actually protect it.
  It's at the same trust level `/` already is — same-origin policy is
  the only thing standing between a hostile page and these responses,
  same as it already is for `/`'s embedded token. This is *not* a new
  security decision; a real login gate replacing this is a later,
  separate PR, tracked in docs/design/security.md.

Everything else — every `/api/*` route and the `/gui/*` fragment routes
that return real job data — stays behind the token.

This is the thin-slice API layer per docs/design/testing-ci.md's "First
prototype's scope": enough to actually start a job and watch it finish
end to end, not the full route set sketched in docs/design/
engine-design.md yet (folders CRUD, held files, the arr passthrough,
SSE log streaming, and the preview/confirm-token pattern from
docs/design/mcp-tools.md are none of them wired up here yet).
"""

from __future__ import annotations

import secrets
import threading
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, Form, Header, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from validatarr.engine import auth, state
from validatarr.engine.config import AppConfig, save_config
from validatarr.engine.job_queue import run_job
from validatarr.engine.models import Job, JobStatus, Mode, PlanEntry

_GUI_DIR = Path(__file__).parent.parent / "gui"


class PlanEntryIn(BaseModel):
    path: str
    size: int
    mode: Mode = Mode.CHECK
    keep_audio: list[int] = []
    keep_subs: list[int] = []
    crf: int | None = None
    preset: str | None = None


class JobIn(BaseModel):
    folder: str
    entries: list[PlanEntryIn]


def _verify_token_dependency(config: AppConfig):
    # Reads config.engine.local_token live on every call, rather than
    # capturing it once — /setup/regenerate-token changes it without a
    # restart, and a stale captured value would silently keep accepting
    # the old (just-regenerated-away) token until the process restarted.
    async def _verify(x_validatarr_token: str | None = Header(default=None)) -> None:
        expected_token = config.engine.local_token or ""
        if not expected_token or x_validatarr_token != expected_token:
            raise HTTPException(status_code=401, detail="missing or invalid local token")

    return _verify


def create_app(
    config: AppConfig,
    base_dir: Path | None = None,
    ffmpeg_path: str = "ffmpeg",
    ffprobe_path: str = "ffprobe",
    config_path: Path | None = None,
) -> FastAPI:
    app = FastAPI(title="Validatarr Engine")
    templates = Jinja2Templates(directory=str(_GUI_DIR / "templates"))
    app.mount("/static", StaticFiles(directory=str(_GUI_DIR / "static")), name="static")

    token_dependency = _verify_token_dependency(config)
    protected = APIRouter(dependencies=[Depends(token_dependency)])

    # --- unprotected: the one bootstrap exception, explained above ----

    @app.get("/", response_class=HTMLResponse)
    async def index(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "index.html",
            {
                "local_token": config.engine.local_token or "",
                "fully_configured": config.is_fully_configured(),
            },
        )

    # --- protected: everything that touches real data -----------------

    @protected.get("/api/status")
    async def get_status() -> dict:
        return {"status": "ok", "version": "0.1.0"}

    @protected.get("/api/config")
    async def get_config() -> dict:
        return config.masked()

    # --- setup/settings page: unprotected, same as "/" above, not a new
    # access-control decision — a real login gate is a later stacked PR.
    # It has to be reachable via a plain browser link/form post, which
    # can't carry the X-Validatarr-Token header at all (only htmx-issued
    # requests, driven by hx-headers, can do that) — so putting it behind
    # the header-based `protected` router would make it unreachable by
    # ordinary navigation, not actually "protected." It already shows
    # the real, unmasked config, same trust level "/" already carries by
    # embedding the raw token in its page source. --------------------

    @app.get("/setup", response_class=HTMLResponse)
    async def setup_form(request: Request) -> HTMLResponse:
        return templates.TemplateResponse(
            request,
            "setup.html",
            {"config": config, "local_token": config.engine.local_token or "", "errors": []},
        )

    @app.post("/setup", response_class=HTMLResponse)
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
        new_password: str = Form(""),
    ) -> HTMLResponse:
        errors = []
        if not (jellyfin_enabled and jellyfin_url and jellyfin_api_key):
            errors.append("Jellyfin must be enabled, with a URL and API key, to continue.")
        if not staging_path:
            errors.append("A staging area path is required.")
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

    @app.post("/setup/regenerate-token", response_class=HTMLResponse)
    async def regenerate_token(request: Request) -> HTMLResponse:
        config.engine.local_token = secrets.token_urlsafe(32)
        save_config(config, config_path)
        return templates.TemplateResponse(
            request,
            "setup.html",
            {"config": config, "local_token": config.engine.local_token or "", "errors": []},
        )

    @protected.post("/api/jobs", status_code=201)
    async def create_job(job_in: JobIn) -> dict:
        job = Job.new(folder=job_in.folder)
        job.entries = [
            PlanEntry(
                path=e.path,
                size=e.size,
                mode=e.mode,
                keep_audio=e.keep_audio,
                keep_subs=e.keep_subs,
                crf=e.crf,
                preset=e.preset,
            )
            for e in job_in.entries
        ]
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
