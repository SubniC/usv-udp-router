from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, status

from .locks import get_apply_lock
from .logging_config import configure_logging
from .models import (
    ApplyRequest,
    ChangeResponse,
    StatusResponse,
    TargetIPRequest,
    TargetIPResponse,
    VideoStreamRequest,
    VideoStreamResponse,
)
from .services.apply_manager import ApplyManager
from .services.systemctl import Systemctl

log = logging.getLogger("usv_udp_router")


def _build_manager() -> ApplyManager:
    use_sudo = os.environ.get("USV_UDP_ROUTER_USE_SUDO", "0") == "1"
    dry_run = os.environ.get("USV_UDP_ROUTER_BLUEOS_DRY_RUN", "0") == "1"
    cfg_env = os.environ.get("USV_UDP_ROUTER_CONFIG")
    cfg_path = Path(cfg_env) if cfg_env else None
    return ApplyManager(
        config_path=cfg_path,
        systemctl=Systemctl(use_sudo=use_sudo),
        blueos_dry_run=dry_run,
    )


def create_app(manager: ApplyManager | None = None) -> FastAPI:
    configure_logging()
    app = FastAPI(title="USV UDP Target Router", version="0.1.0")
    mgr = manager or _build_manager()
    expected_token = os.environ.get("USV_UDP_ROUTER_TOKEN") or None

    @app.on_event("startup")
    def _reapply_on_startup() -> None:
        # ardupilot-manager re-creates 'GCS Client Link' on every reboot,
        # which would either conflict with our endpoint or duplicate udpout
        # traffic. Reapply the persisted target_ip once on boot to disable
        # any blocking native endpoint and ensure ours is in place. Errors
        # are logged but never crash the API — the operator can call POST
        # /apply later if BlueOS isn't ready yet.
        if os.environ.get("USV_UDP_ROUTER_REAPPLY_ON_STARTUP", "1") != "1":
            return
        try:
            cfg = mgr.load()
            log.info("reapplying persisted target_ip on startup: %s", cfg.target_ip)
            _, _, ok = mgr.apply(cfg.target_ip)
            if not ok:
                log.warning("startup reapply did not fully succeed; see /status")
        except Exception:
            log.exception("startup reapply failed")

    def auth(authorization: Annotated[str | None, Header()] = None) -> None:
        if expected_token is None:
            return
        if authorization != f"Bearer {expected_token}":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="invalid or missing bearer token",
            )

    @app.get("/target-ip", response_model=TargetIPResponse)
    def get_target_ip(_: None = Depends(auth)) -> TargetIPResponse:
        cfg = mgr.load()
        return TargetIPResponse(target_ip=cfg.target_ip, updated_at=cfg.updated_at)

    @app.post("/target-ip", response_model=ChangeResponse)
    async def post_target_ip(
        body: TargetIPRequest, _: None = Depends(auth)
    ) -> ChangeResponse:
        async with get_apply_lock():
            previous = mgr.previous_target_ip
            if body.target_ip == previous and not body.force:
                cfg = mgr.load()
                log.info("target_ip unchanged (%s); skipping apply", previous)
                return ChangeResponse(
                    target_ip=cfg.target_ip,
                    previous_target_ip=previous,
                    changed=False,
                    results={},
                )
            cfg, results, ok = mgr.apply(body.target_ip)
            response = ChangeResponse(
                target_ip=cfg.target_ip,
                previous_target_ip=previous,
                changed=cfg.target_ip != previous,
                results=results,
            )
            if not ok:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=response.model_dump(mode="json"),
                )
            return response

    @app.post("/apply", response_model=ChangeResponse)
    async def apply_current(
        body: ApplyRequest | None = None, _: None = Depends(auth)
    ) -> ChangeResponse:
        async with get_apply_lock():
            previous = mgr.previous_target_ip
            cfg, results, ok = mgr.apply(previous)
            response = ChangeResponse(
                target_ip=cfg.target_ip,
                previous_target_ip=previous,
                changed=False,
                results=results,
            )
            if not ok:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=response.model_dump(mode="json"),
                )
            return response

    @app.get("/video/stream", response_model=VideoStreamResponse)
    def get_video_stream(_: None = Depends(auth)) -> VideoStreamResponse:
        try:
            return mgr.get_video_stream()
        except LookupError as exc:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail=str(exc)
            ) from exc

    @app.post("/video/stream", response_model=VideoStreamResponse)
    async def post_video_stream(
        body: VideoStreamRequest, _: None = Depends(auth)
    ) -> VideoStreamResponse:
        async with get_apply_lock():
            try:
                response, ok = mgr.set_video_stream(body.variant, force=body.force)
            except LookupError as exc:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT, detail=str(exc)
                ) from exc
            if not ok:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=response.model_dump(mode="json"),
                )
            return response

    @app.get("/status", response_model=StatusResponse)
    def get_status(_: None = Depends(auth)) -> StatusResponse:
        cfg, statuses = mgr.status()
        return StatusResponse(
            target_ip=cfg.target_ip,
            updated_at=cfg.updated_at,
            services=statuses,
        )

    return app


app = create_app()
