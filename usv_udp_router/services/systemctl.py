from __future__ import annotations

import logging
import shutil
import subprocess
from dataclasses import dataclass

log = logging.getLogger(__name__)


@dataclass
class CommandResult:
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.returncode == 0


class SystemctlError(RuntimeError):
    pass


class Systemctl:
    """Thin wrapper around `systemctl`. Optional `sudo` for non-root deployment."""

    def __init__(
        self,
        *,
        use_sudo: bool = False,
        binary: str | None = None,
        sudo_binary: str = "/usr/bin/sudo",
        timeout: float = 15.0,
    ) -> None:
        self.use_sudo = use_sudo
        self.binary = binary or shutil.which("systemctl") or "/bin/systemctl"
        self.sudo_binary = sudo_binary
        self.timeout = timeout

    def _build(self, *args: str) -> list[str]:
        cmd = [self.binary, *args]
        if self.use_sudo:
            cmd = [self.sudo_binary, "-n", *cmd]
        return cmd

    def _run(self, *args: str, check: bool = False) -> CommandResult:
        cmd = self._build(*args)
        log.info("systemctl: %s", " ".join(cmd))
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self.timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise SystemctlError(f"timeout running {' '.join(cmd)}") from exc
        except FileNotFoundError as exc:
            raise SystemctlError(f"systemctl not found: {self.binary}") from exc
        result = CommandResult(
            returncode=proc.returncode,
            stdout=(proc.stdout or "").strip(),
            stderr=(proc.stderr or "").strip(),
        )
        if check and not result.ok:
            raise SystemctlError(
                f"systemctl {' '.join(args)} failed (rc={result.returncode}): {result.stderr}"
            )
        return result

    def restart(self, unit: str) -> CommandResult:
        return self._run("restart", unit)

    def stop(self, unit: str) -> CommandResult:
        return self._run("stop", unit)

    def is_active(self, unit: str) -> bool:
        # `is-active` returns 0 when active, non-zero otherwise. stdout is the state.
        result = self._run("is-active", unit)
        return result.stdout == "active"

    def daemon_reload(self) -> CommandResult:
        return self._run("daemon-reload")
