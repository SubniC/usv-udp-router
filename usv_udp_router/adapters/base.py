from __future__ import annotations

from typing import Protocol

from ..models import ServiceApplyResult, ServiceStatus


class ServiceAdapter(Protocol):
    name: str

    def get_current_target_ip(self) -> str | None: ...

    def apply_target_ip(self, target_ip: str) -> ServiceApplyResult: ...

    def status(self) -> ServiceStatus: ...
