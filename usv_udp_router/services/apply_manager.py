from __future__ import annotations

import logging
from pathlib import Path

from ..adapters.blueos_mavlink import BlueOSMavlinkEndpointAdapter
from ..adapters.systemd_env import (
    SystemdEnvAdapter,
    get_value,
    parse_env_file,
    render_env_file,
    set_value,
)
from ..config import backups_dir as default_backups_dir
from ..config import load_config, save_config
from ..models import (
    BlueOSMavlinkEndpointService,
    BlueOSUnknownService,
    ConfigModel,
    ServiceApplyResult,
    ServiceStatus,
    SystemdEnvService,
    VideoStreamResponse,
    VideoStreamVariant,
    utcnow,
)
from .atomic_io import backup, write_atomic
from .systemctl import Systemctl, SystemctlError

log = logging.getLogger(__name__)

# Services whose failure must abort the persistence of the new IP.
CRITICAL_SERVICE_NAMES = {"mavlink", "video", "xsens", "starfish"}


class ApplyManager:
    def __init__(
        self,
        *,
        config_path: Path | None = None,
        systemctl: Systemctl | None = None,
        backups_dir: Path | None = None,
        blueos_dry_run: bool = False,
    ) -> None:
        self._config_path = config_path
        self._systemctl = systemctl or Systemctl()
        self._backups_dir = backups_dir or default_backups_dir()
        self._blueos_dry_run = blueos_dry_run

    def load(self) -> ConfigModel:
        return load_config(self._config_path)

    def _build_adapters(self, cfg: ConfigModel) -> dict[str, object]:
        adapters: dict[str, object] = {}
        for name, svc in cfg.services.items():
            if isinstance(svc, SystemdEnvService):
                adapters[name] = SystemdEnvAdapter(
                    name, svc, systemctl=self._systemctl, backups_dir=self._backups_dir,
                )
            elif isinstance(svc, BlueOSMavlinkEndpointService):
                adapters[name] = BlueOSMavlinkEndpointAdapter(
                    name, svc, dry_run=self._blueos_dry_run,
                )
            elif isinstance(svc, BlueOSUnknownService):
                adapters[name] = _UnknownAdapter(name, svc)
            else:  # pragma: no cover - defensive
                raise TypeError(f"unsupported service config type: {type(svc).__name__}")
        return adapters

    def _close(self, adapters: dict[str, object]) -> None:
        for ad in adapters.values():
            close = getattr(ad, "close", None)
            if callable(close):
                try:
                    close()
                except Exception:  # pragma: no cover
                    log.exception("error closing adapter")

    def apply(self, target_ip: str) -> tuple[ConfigModel, dict[str, ServiceApplyResult], bool]:
        """Apply target_ip across all services. Returns (config, results, ok_to_persist)."""
        cfg = self.load()
        previous = cfg.target_ip
        adapters = self._build_adapters(cfg)
        results: dict[str, ServiceApplyResult] = {}
        try:
            for name, ad in adapters.items():
                log.info("applying target_ip=%s on service=%s", target_ip, name)
                results[name] = ad.apply_target_ip(target_ip)  # type: ignore[attr-defined]
        finally:
            self._close(adapters)

        critical_failed = any(
            name in CRITICAL_SERVICE_NAMES
            and r.enabled
            and r.ok is False
            for name, r in results.items()
        )
        ok_to_persist = not critical_failed

        if ok_to_persist and target_ip != previous:
            cfg = cfg.model_copy(update={"target_ip": target_ip, "updated_at": utcnow()})
            save_config(cfg, self._config_path)
        elif ok_to_persist and target_ip == previous:
            # Refresh updated_at on explicit re-apply with same IP.
            cfg = cfg.model_copy(update={"updated_at": utcnow()})
            save_config(cfg, self._config_path)

        return cfg, results, ok_to_persist

    def status(self) -> tuple[ConfigModel, dict[str, ServiceStatus]]:
        cfg = self.load()
        adapters = self._build_adapters(cfg)
        statuses: dict[str, ServiceStatus] = {}
        try:
            for name, ad in adapters.items():
                statuses[name] = ad.status()  # type: ignore[attr-defined]
        finally:
            self._close(adapters)
        return cfg, statuses

    @property
    def previous_target_ip(self) -> str:
        return self.load().target_ip

    # --- Video stream variant (main/sub) ---------------------------------
    #
    # The variant lives in `video.env` as `STREAM_VARIANT` and is orthogonal
    # to `target_ip`. The router exposes it via `GET/POST /video/stream`.

    _VIDEO_VARIANT_VAR = "STREAM_VARIANT"
    _VIDEO_DEFAULT_VARIANT: VideoStreamVariant = "main"

    def _video_service(self) -> tuple[str, SystemdEnvService]:
        cfg = self.load()
        svc = cfg.services.get("video")
        if not isinstance(svc, SystemdEnvService):
            raise LookupError("video service is not configured as systemd_env")
        return "video", svc

    def get_video_stream(self) -> VideoStreamResponse:
        _, svc = self._video_service()
        path = Path(svc.env_file)
        variant: VideoStreamVariant = self._VIDEO_DEFAULT_VARIANT
        if path.exists():
            parsed = parse_env_file(path.read_text(encoding="utf-8"))
            value = get_value(parsed, self._VIDEO_VARIANT_VAR)
            if value in ("main", "sub", "off"):
                variant = value  # type: ignore[assignment]
        return VideoStreamResponse(variant=variant)

    def set_video_stream(
        self, variant: VideoStreamVariant, *, force: bool = False
    ) -> tuple[VideoStreamResponse, bool]:
        """Update STREAM_VARIANT in video.env and restart the unit.

        Returns (response, ok). Idempotent: if variant unchanged and unit
        active, no restart is performed.
        """
        _, svc = self._video_service()
        if not svc.enabled:
            return (
                VideoStreamResponse(
                    variant=variant, action="disabled", ok=None,
                ),
                True,
            )

        env_path = Path(svc.env_file)
        try:
            parsed = (
                parse_env_file(env_path.read_text(encoding="utf-8"))
                if env_path.exists()
                else []
            )
            current = get_value(parsed, self._VIDEO_VARIANT_VAR) or self._VIDEO_DEFAULT_VARIANT

            if current == variant and not force:
                active = self._unit_is_active(svc.unit)
                if variant == "off":
                    # off + already inactive = success state, not an error.
                    action = "noop_inactive" if not active else "noop_active"
                    ok = (not active) if variant == "off" else active
                    return (
                        VideoStreamResponse(
                            variant=variant, action=action, ok=ok,
                            error=None if ok else (
                                "unit still active despite variant=off"
                                if active
                                else "unit not active"
                            ),
                        ),
                        ok,
                    )
                action = "noop_active" if active else "noop_inactive"
                return (
                    VideoStreamResponse(
                        variant=variant, action=action, ok=active,
                        error=None if active else "unit not active",
                    ),
                    active,
                )

            backup(env_path, self._backups_dir)
            updated = set_value(parsed, self._VIDEO_VARIANT_VAR, variant)
            write_atomic(env_path, render_env_file(updated))

            if variant == "off":
                # Stop (don't restart). The wrapper script also short-circuits
                # on STREAM_VARIANT=off so reboot is safe even if systemd
                # auto-starts the unit before the API runs.
                stop = self._systemctl.stop(svc.unit)
                if not stop.ok:
                    err = stop.stderr or f"rc={stop.returncode}"
                    return (
                        VideoStreamResponse(
                            variant=variant, action="stop_failed",
                            ok=False, error=err,
                        ),
                        False,
                    )
                active = self._unit_is_active(svc.unit)
                if active:
                    return (
                        VideoStreamResponse(
                            variant=variant,
                            action="variant_updated_stop_still_active",
                            ok=False, error="unit still active after stop",
                        ),
                        False,
                    )
                log.info("video stream variant updated to off (service stopped)")
                return (
                    VideoStreamResponse(
                        variant=variant,
                        action="variant_off_and_service_stopped",
                        ok=True,
                    ),
                    True,
                )

            restart = self._systemctl.restart(svc.unit)
            if not restart.ok:
                err = restart.stderr or f"rc={restart.returncode}"
                return (
                    VideoStreamResponse(
                        variant=variant, action="restart_failed",
                        ok=False, error=err,
                    ),
                    False,
                )
            active = self._unit_is_active(svc.unit)
            if not active:
                return (
                    VideoStreamResponse(
                        variant=variant,
                        action="variant_updated_restart_inactive",
                        ok=False, error="unit not active after restart",
                    ),
                    False,
                )
            log.info("video stream variant updated to %s", variant)
            return (
                VideoStreamResponse(
                    variant=variant,
                    action="variant_updated_and_service_restarted",
                    ok=True,
                ),
                True,
            )
        except SystemctlError as exc:
            log.exception("systemctl error updating video stream variant")
            return (
                VideoStreamResponse(
                    variant=variant, action="systemctl_error",
                    ok=False, error=str(exc),
                ),
                False,
            )
        except OSError as exc:
            log.exception("io error updating video stream variant")
            return (
                VideoStreamResponse(
                    variant=variant, action="io_error",
                    ok=False, error=str(exc),
                ),
                False,
            )

    def _unit_is_active(self, unit: str) -> bool:
        try:
            return self._systemctl.is_active(unit)
        except SystemctlError:
            return False


class _UnknownAdapter:
    def __init__(self, name: str, cfg: BlueOSUnknownService) -> None:
        self.name = name
        self.config = cfg

    def get_current_target_ip(self) -> str | None:
        return None

    def apply_target_ip(self, target_ip: str) -> ServiceApplyResult:
        return ServiceApplyResult(
            enabled=self.config.enabled, ok=None, action="not_configured_yet"
        )

    def status(self) -> ServiceStatus:
        return ServiceStatus(
            enabled=self.config.enabled,
            extra={"notes": self.config.notes} if self.config.notes else None,
        )
