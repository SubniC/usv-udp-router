from __future__ import annotations

import logging
from typing import Any

import httpx

from ..models import (
    BlueOSMavlinkEndpointService,
    ServiceApplyResult,
    ServiceStatus,
)

log = logging.getLogger(__name__)


class BlueOSMavlinkEndpointAdapter:
    """Manages a single, owned MAVLink endpoint in BlueOS ArduPilot Manager.

    Strategy:
      - Identify endpoint by (name, owner). Never touch endpoints we do not own
        nor any with `protected=True`.
      - If found and matches target_ip/port -> noop.
      - If found but differs -> DELETE + POST (recreate; BlueOS update is unreliable).
      - If not found -> POST.
    """

    def __init__(
        self,
        name: str,
        config: BlueOSMavlinkEndpointService,
        *,
        client: httpx.Client | None = None,
        dry_run: bool = False,
        timeout: float = 90.0,
    ) -> None:
        self.name = name
        self.config = config
        self.dry_run = dry_run
        self._owns_client = client is None
        self._client = client or httpx.Client(
            base_url=config.base_url, timeout=timeout, follow_redirects=True
        )
        self._last_error: str | None = None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "BlueOSMavlinkEndpointAdapter":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def _list_endpoints(self) -> list[dict[str, Any]]:
        resp = self._client.get("/endpoints")
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, list):
            raise RuntimeError(f"unexpected /endpoints payload: {type(data).__name__}")
        return data

    def _find_owned(self, endpoints: list[dict[str, Any]]) -> dict[str, Any] | None:
        for ep in endpoints:
            if (
                ep.get("name") == self.config.endpoint_name
                and ep.get("owner") == self.config.owner
            ):
                return ep
        return None

    def _build_payload(self, target_ip: str) -> dict[str, Any]:
        return {
            "name": self.config.endpoint_name,
            "owner": self.config.owner,
            "connection_type": self.config.connection_type,
            "place": target_ip,
            "argument": self.config.port,
            "persistent": True,
            "enabled": True,
            "protected": False,
        }

    def _delete(self, endpoint: dict[str, Any]) -> None:
        # ArduPilot Manager accepts the endpoint body for DELETE.
        resp = self._client.request("DELETE", "/endpoints", json=[endpoint])
        resp.raise_for_status()

    def _create(self, payload: dict[str, Any]) -> None:
        resp = self._client.post("/endpoints", json=[payload])
        resp.raise_for_status()

    def _disable_in_place(self, endpoint: dict[str, Any]) -> None:
        """Disable an endpoint by recreating it with enabled=False.

        BlueOS doesn't expose a clean update endpoint, so the only reliable
        way is DELETE + POST. We strip pydantic internals returned by the
        list endpoint before re-posting.
        """
        replacement = {k: v for k, v in endpoint.items() if not k.startswith("__")}
        replacement["enabled"] = False
        self._delete(endpoint)
        self._create(replacement)

    def _find_blocking_conflicts(
        self, endpoints: list[dict[str, Any]], target_ip: str
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Partition non-owned conflicts on (connection_type, argument).

        Returns (matching_target, blocking) where:
          - matching_target: enabled, non-protected, non-owned endpoints with
            the same place as target_ip — they already route where we want.
          - blocking: same as above but with a different place — they would
            send duplicate traffic somewhere else and must be disabled.

        Owned, protected and disabled endpoints are ignored (we never touch
        protected ones; disabled ones don't generate traffic).
        """
        matching: list[dict[str, Any]] = []
        blocking: list[dict[str, Any]] = []
        for ep in endpoints:
            if (
                ep.get("name") == self.config.endpoint_name
                and ep.get("owner") == self.config.owner
            ):
                continue  # ours
            if ep.get("protected") is True:
                continue
            if ep.get("enabled") is not True:
                continue
            if ep.get("connection_type") != self.config.connection_type:
                continue
            if ep.get("argument") != self.config.port:
                continue
            if ep.get("place") == target_ip:
                matching.append(ep)
            else:
                blocking.append(ep)
        return matching, blocking

    def get_current_target_ip(self) -> str | None:
        try:
            ep = self._find_owned(self._list_endpoints())
        except (httpx.HTTPError, RuntimeError) as exc:
            self._last_error = str(exc)
            return None
        if ep is None:
            return None
        place = ep.get("place")
        return place if isinstance(place, str) else None

    def apply_target_ip(self, target_ip: str) -> ServiceApplyResult:
        if not self.config.enabled:
            return ServiceApplyResult(enabled=False, ok=None, action="disabled")

        try:
            endpoints = self._list_endpoints()
        except httpx.HTTPError as exc:
            self._last_error = str(exc)
            log.exception("failed to list BlueOS MAVLink endpoints")
            return ServiceApplyResult(
                enabled=True, ok=False, action="blueos_unreachable", error=str(exc)
            )

        existing = self._find_owned(endpoints)

        if existing is not None and existing.get("protected") is True:
            self._last_error = "owned endpoint is marked protected; refusing to modify"
            return ServiceApplyResult(
                enabled=True, ok=False, action="refused_protected",
                error=self._last_error,
            )

        # Resolve conflicts with non-owned endpoints on the same (type, port).
        # ArduPilot Manager auto-recreates 'GCS Client Link' (owner=
        # ardupilot-manager, udpout 192.168.2.1:14550) on every boot. Without
        # this step we either get EndpointCreationFail (when target_ip equals
        # 192.168.2.1) or duplicate MAVLink traffic (when target_ip differs).
        matching_native, blocking = self._find_blocking_conflicts(endpoints, target_ip)

        if self.dry_run:
            if matching_native and existing is None:
                action = "dry_run_native_endpoint_routes_target"
            elif matching_native and existing is not None:
                action = "dry_run_remove_self_native_suffices"
            else:
                action = "dry_run_recreate" if existing else "dry_run_create"
            return ServiceApplyResult(
                enabled=True, ok=True, action=action,
                error=(
                    f"would disable {len(blocking)} blocking endpoint(s)"
                    if blocking
                    else None
                ),
            )

        try:
            for conflict in blocking:
                log.info(
                    "disabling conflicting endpoint name=%s owner=%s place=%s",
                    conflict.get("name"), conflict.get("owner"), conflict.get("place"),
                )
                self._disable_in_place(conflict)

            if matching_native:
                # A non-owned endpoint already routes to target_ip on the right
                # (type, port). Keep it; remove ours if present so we don't
                # duplicate traffic.
                if existing is not None:
                    self._delete(existing)
                    action = "removed_self_native_endpoint_suffices"
                else:
                    action = "noop_native_endpoint_routes_target"
                self._last_error = None
                return ServiceApplyResult(enabled=True, ok=True, action=action)

            payload = self._build_payload(target_ip)

            if existing is not None:
                same_place = existing.get("place") == target_ip
                same_port = existing.get("argument") == self.config.port
                same_type = existing.get("connection_type") == self.config.connection_type
                if same_place and same_port and same_type and existing.get("enabled", True):
                    self._last_error = None
                    return ServiceApplyResult(
                        enabled=True, ok=True, action="noop_already_matching"
                    )
                self._delete(existing)
                self._create(payload)
                action = "recreated_blueos_endpoint"
            else:
                self._create(payload)
                action = "created_blueos_endpoint"
        except httpx.HTTPError as exc:
            self._last_error = str(exc)
            log.exception("failed to apply BlueOS MAVLink endpoint")
            return ServiceApplyResult(
                enabled=True, ok=False, action="blueos_api_error", error=str(exc)
            )

        self._last_error = None
        return ServiceApplyResult(enabled=True, ok=True, action=action)

    def status(self) -> ServiceStatus:
        if not self.config.enabled:
            return ServiceStatus(enabled=False)
        try:
            endpoints = self._list_endpoints()
        except (httpx.HTTPError, RuntimeError) as exc:
            self._last_error = str(exc)
            return ServiceStatus(enabled=True, last_error=str(exc))
        ep = self._find_owned(endpoints)
        if ep is None:
            return ServiceStatus(
                enabled=True, current_target_ip=None,
                last_error=self._last_error,
                extra={"present": "false"},
            )
        return ServiceStatus(
            enabled=True,
            current_target_ip=ep.get("place"),
            last_error=self._last_error,
            extra={
                "present": "true",
                "connection_type": str(ep.get("connection_type")),
                "argument": str(ep.get("argument")),
                "protected": str(ep.get("protected")),
                "enabled": str(ep.get("enabled")),
            },
        )
