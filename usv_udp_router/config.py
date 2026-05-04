from __future__ import annotations

import json
import os
from pathlib import Path

from .models import (
    BlueOSMavlinkEndpointService,
    BlueOSUnknownService,
    ConfigModel,
    SystemdEnvService,
    utcnow,
)
from .services.atomic_io import backup, write_atomic

DEFAULT_CONFIG_PATH = "/etc/usv-udp-router/config.json"
DEFAULT_BACKUPS_DIR = "/etc/usv-udp-router/backups"


def config_path() -> Path:
    return Path(os.environ.get("USV_UDP_ROUTER_CONFIG", DEFAULT_CONFIG_PATH))


def backups_dir() -> Path:
    return Path(os.environ.get("USV_UDP_ROUTER_BACKUPS", DEFAULT_BACKUPS_DIR))


def default_config() -> ConfigModel:
    return ConfigModel(
        target_ip="192.168.2.1",
        updated_at=utcnow(),
        services={
            "mavlink": BlueOSMavlinkEndpointService(enabled=True),
            "video": SystemdEnvService(
                enabled=True,
                unit="rtsp2rtp-local.service",
                env_file="/etc/usv-udp-router/video.env",
                ip_var="DST_IP",
            ),
            "xsens": SystemdEnvService(
                enabled=True,
                unit="xsens-nmea.service",
                env_file="/etc/usv-udp-router/xsens.env",
                ip_var="UDP_DEST_IP",
                port_var="UDP_DEST_PORT",
                port=1515,
            ),
            "ping1d": BlueOSUnknownService(
                enabled=False,
                notes="Confirmar si usa Ping Service o Serial Bridges",
            ),
            "starfish": SystemdEnvService(
                enabled=True,
                unit="StarFish.service",
                env_file="/etc/usv-udp-router/starfish.env",
                ip_var="UDP_DEST_IP",
                port_var="UDP_DEST_PORT",
                port=9999,
            ),
        },
    )


def load_config(path: Path | None = None) -> ConfigModel:
    p = path or config_path()
    if not p.exists():
        cfg = default_config()
        save_config(cfg, p)
        return cfg
    raw = p.read_text(encoding="utf-8")
    return ConfigModel.model_validate_json(raw)


def save_config(cfg: ConfigModel, path: Path | None = None) -> None:
    p = path or config_path()
    if p.exists():
        backup(p, backups_dir())
    payload = cfg.model_dump_json(indent=2)
    write_atomic(p, payload + "\n")
