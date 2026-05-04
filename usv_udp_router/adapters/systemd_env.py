from __future__ import annotations

import logging
from pathlib import Path

from ..models import ServiceApplyResult, ServiceStatus, SystemdEnvService
from ..services.atomic_io import backup, write_atomic
from ..services.systemctl import Systemctl, SystemctlError

log = logging.getLogger(__name__)


def parse_env_file(text: str) -> list[tuple[str, str | None, str]]:
    """Return list of (kind, key, raw_line). kind in {'kv','other'}.

    Preserves order, comments and blank lines so writes round-trip cleanly.
    """
    out: list[tuple[str, str | None, str]] = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            out.append(("other", None, line))
            continue
        if "=" in stripped and not stripped.startswith("="):
            key = stripped.split("=", 1)[0].strip()
            if key.isidentifier() or all(c.isalnum() or c == "_" for c in key):
                out.append(("kv", key, line))
                continue
        out.append(("other", None, line))
    return out


def render_env_file(parsed: list[tuple[str, str | None, str]]) -> str:
    return "\n".join(line for _, _, line in parsed) + "\n"


def get_value(parsed: list[tuple[str, str | None, str]], key: str) -> str | None:
    for kind, k, raw in parsed:
        if kind == "kv" and k == key:
            _, _, val = raw.partition("=")
            v = val.strip()
            if (v.startswith('"') and v.endswith('"')) or (v.startswith("'") and v.endswith("'")):
                v = v[1:-1]
            return v
    return None


def set_value(
    parsed: list[tuple[str, str | None, str]], key: str, value: str
) -> list[tuple[str, str | None, str]]:
    new_line = f"{key}={value}"
    found = False
    out: list[tuple[str, str | None, str]] = []
    for kind, k, raw in parsed:
        if kind == "kv" and k == key:
            out.append(("kv", key, new_line))
            found = True
        else:
            out.append((kind, k, raw))
    if not found:
        out.append(("kv", key, new_line))
    return out


class SystemdEnvAdapter:
    def __init__(
        self,
        name: str,
        config: SystemdEnvService,
        *,
        systemctl: Systemctl,
        backups_dir: Path,
    ) -> None:
        self.name = name
        self.config = config
        self.systemctl = systemctl
        self.backups_dir = backups_dir
        self._last_error: str | None = None

    def _read_parsed(self) -> list[tuple[str, str | None, str]]:
        path = Path(self.config.env_file)
        if not path.exists():
            return []
        return parse_env_file(path.read_text(encoding="utf-8"))

    def get_current_target_ip(self) -> str | None:
        parsed = self._read_parsed()
        if not parsed:
            return None
        return get_value(parsed, self.config.ip_var)

    def apply_target_ip(self, target_ip: str) -> ServiceApplyResult:
        if not self.config.enabled:
            return ServiceApplyResult(enabled=False, ok=None, action="disabled")

        env_path = Path(self.config.env_file)
        try:
            parsed = self._read_parsed()
            current_ip = get_value(parsed, self.config.ip_var)
            current_port = (
                get_value(parsed, self.config.port_var) if self.config.port_var else None
            )

            new_port = str(self.config.port) if self.config.port is not None else current_port
            ip_unchanged = current_ip == target_ip
            port_unchanged = (
                self.config.port_var is None or current_port == new_port
            )

            if ip_unchanged and port_unchanged and env_path.exists():
                # Still verify the unit is active; do not restart.
                active = self._is_active_safe()
                action = "noop_active" if active else "noop_inactive"
                ok = active
                self._last_error = None if ok else "unit not active"
                return ServiceApplyResult(enabled=True, ok=ok, action=action,
                                          error=self._last_error)

            backup(env_path, self.backups_dir)
            updated = set_value(parsed, self.config.ip_var, target_ip)
            if self.config.port_var and new_port is not None:
                updated = set_value(updated, self.config.port_var, new_port)
            write_atomic(env_path, render_env_file(updated))

            restart = self.systemctl.restart(self.config.unit)
            if not restart.ok:
                self._last_error = restart.stderr or f"rc={restart.returncode}"
                return ServiceApplyResult(
                    enabled=True, ok=False, action="restart_failed",
                    error=self._last_error,
                )

            active = self._is_active_safe()
            if not active:
                self._last_error = "unit not active after restart"
                return ServiceApplyResult(
                    enabled=True, ok=False,
                    action="env_updated_restart_inactive",
                    error=self._last_error,
                )

            self._last_error = None
            return ServiceApplyResult(
                enabled=True, ok=True, action="env_updated_and_service_restarted"
            )
        except SystemctlError as exc:
            self._last_error = str(exc)
            log.exception("systemctl error for %s", self.name)
            return ServiceApplyResult(
                enabled=True, ok=False, action="systemctl_error", error=str(exc)
            )
        except OSError as exc:
            self._last_error = str(exc)
            log.exception("io error for %s", self.name)
            return ServiceApplyResult(
                enabled=True, ok=False, action="io_error", error=str(exc)
            )

    def _is_active_safe(self) -> bool:
        try:
            return self.systemctl.is_active(self.config.unit)
        except SystemctlError as exc:
            self._last_error = str(exc)
            return False

    def status(self) -> ServiceStatus:
        return ServiceStatus(
            enabled=self.config.enabled,
            current_target_ip=self.get_current_target_ip(),
            systemd_active=self._is_active_safe() if self.config.enabled else None,
            last_error=self._last_error,
        )
