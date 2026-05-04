from __future__ import annotations

import ipaddress
from datetime import datetime, timezone
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _validate_ipv4(value: str) -> str:
    if not isinstance(value, str):
        raise TypeError("target_ip must be a string")
    s = value.strip()
    if not s:
        raise ValueError("target_ip is empty")
    if "/" in s:
        raise ValueError("CIDR notation is not allowed")
    if ":" in s:
        raise ValueError("port-embedded IP is not allowed")
    try:
        addr = ipaddress.ip_address(s)
    except ValueError as exc:
        raise ValueError(f"invalid IP: {s}") from exc
    if not isinstance(addr, ipaddress.IPv4Address):
        raise ValueError("only IPv4 is supported in this version")
    return str(addr)


class IPv4Field(str):
    pass


class SystemdEnvService(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["systemd_env"] = "systemd_env"
    enabled: bool = True
    unit: str
    env_file: str
    ip_var: str = "UDP_DEST_IP"
    port_var: str | None = None
    port: int | None = None


class BlueOSMavlinkEndpointService(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["blueos_mavlink_endpoint"] = "blueos_mavlink_endpoint"
    enabled: bool = True
    endpoint_name: str = "USV UDP Surface"
    owner: str = "usv-udp-router"
    connection_type: Literal["udpout", "udpin", "tcpout", "tcpin"] = "udpout"
    port: int = 14550
    base_url: str = "http://127.0.0.1/ardupilot-manager/v1.0"


class BlueOSUnknownService(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["blueos_unknown"] = "blueos_unknown"
    enabled: bool = False
    notes: str = ""


ServiceConfig = Annotated[
    Union[SystemdEnvService, BlueOSMavlinkEndpointService, BlueOSUnknownService],
    Field(discriminator="type"),
]


class ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_ip: str
    updated_at: datetime
    services: dict[str, ServiceConfig]

    @field_validator("target_ip")
    @classmethod
    def _check_ip(cls, v: str) -> str:
        return _validate_ipv4(v)


class TargetIPRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_ip: str
    force: bool = False

    @field_validator("target_ip")
    @classmethod
    def _check_ip(cls, v: str) -> str:
        return _validate_ipv4(v)


class ApplyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    restart_services: bool = True


VideoStreamVariant = Literal["main", "sub", "off"]


class VideoStreamRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    variant: VideoStreamVariant
    force: bool = False


class VideoStreamResponse(BaseModel):
    variant: VideoStreamVariant
    available: list[str] = ["main", "sub", "off"]
    action: str | None = None
    ok: bool | None = None
    error: str | None = None


class ServiceApplyResult(BaseModel):
    enabled: bool
    ok: bool | None
    action: str
    error: str | None = None


class TargetIPResponse(BaseModel):
    target_ip: str
    updated_at: datetime


class ChangeResponse(BaseModel):
    target_ip: str
    previous_target_ip: str | None
    changed: bool
    results: dict[str, ServiceApplyResult]


class ServiceStatus(BaseModel):
    enabled: bool
    current_target_ip: str | None = None
    systemd_active: bool | None = None
    last_error: str | None = None
    extra: dict[str, str] | None = None


class StatusResponse(BaseModel):
    target_ip: str
    updated_at: datetime
    services: dict[str, ServiceStatus]


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
