from __future__ import annotations

import logging
from typing import Any

import httpx

from ..models import ServiceApplyResult, ServiceStatus

log = logging.getLogger(__name__)


class BlueOSPingBridgeAdapter:
    """STUB — disabled by default.

    Intended target: BlueOS Bridget service (Serial Bridges) on port 27353,
    typically reachable via the BlueOS proxy at `/bridget/v1.0/` or directly
    at `http://127.0.0.1:27353/`.

    DO NOT enable in production until the following are confirmed on the boat:
      1. Whether Ping 1D is exposed through Bridget at all (vs Ping Service or
         a custom script).
      2. The exact REST routes for list / create / delete bridges in the
         deployed BlueOS version.
      3. The serial device path of the Ping 1D (`/dev/serial/by-id/...`).
      4. Whether existing bridges are owned by the operator or by BlueOS.

    Investigation commands (run on the boat):

        curl -s http://127.0.0.1/helper/v1.0/web_services | jq .
        curl -s http://127.0.0.1/bridget/v1.0/bridges | jq .
        curl -s http://127.0.0.1:27353/bridges 2>/dev/null | jq .
        ss -lunp | grep -E '275|9090'
        ps aux | grep -Ei 'bridge|ping'

    Until confirmed, every operation returns a "not_configured_yet" result so
    the ApplyManager treats Ping 1D as disabled without ever touching BlueOS.
    """

    def __init__(
        self,
        name: str,
        config: Any,
        *,
        client: httpx.Client | None = None,
    ) -> None:
        self.name = name
        self.config = config
        self._client = client
        self._owns_client = client is None
        self._last_error: str | None = None

    def close(self) -> None:
        if self._owns_client and self._client is not None:
            self._client.close()

    def get_current_target_ip(self) -> str | None:
        return None

    def apply_target_ip(self, target_ip: str) -> ServiceApplyResult:
        return ServiceApplyResult(
            enabled=False,
            ok=None,
            action="not_configured_yet",
            error="ping1d adapter is a stub; see adapters/blueos_ping.py",
        )

    def status(self) -> ServiceStatus:
        return ServiceStatus(
            enabled=False,
            extra={
                "stub": "true",
                "next_step": "investigate Bridget at /bridget/v1.0/ on the boat",
            },
        )
