from pathlib import Path
from unittest.mock import MagicMock

import httpx
import respx

from usv_udp_router.config import save_config
from usv_udp_router.models import (
    BlueOSMavlinkEndpointService,
    ConfigModel,
    SystemdEnvService,
    utcnow,
)
from usv_udp_router.services.apply_manager import ApplyManager
from usv_udp_router.services.systemctl import CommandResult


BASE = "http://blueos.test/ardupilot-manager/v1.0"


def _seed_config(tmp_path: Path) -> Path:
    xsens_env = tmp_path / "xsens.env"
    xsens_env.write_text(
        "UDP_DEST_IP=192.168.2.1\nUDP_DEST_PORT=1515\nMIRROR_IP=192.168.2.15\n",
        encoding="utf-8",
    )
    starfish_env = tmp_path / "starfish.env"
    starfish_env.write_text(
        "UDP_DEST_IP=192.168.2.1\nUDP_DEST_PORT=9999\n", encoding="utf-8"
    )
    cfg = ConfigModel(
        target_ip="192.168.2.1",
        updated_at=utcnow(),
        services={
            "xsens": SystemdEnvService(
                enabled=True, unit="xsens-nmea.service", env_file=str(xsens_env),
                ip_var="UDP_DEST_IP", port_var="UDP_DEST_PORT", port=1515,
            ),
            "starfish": SystemdEnvService(
                enabled=True, unit="StarFish.service", env_file=str(starfish_env),
                ip_var="UDP_DEST_IP", port_var="UDP_DEST_PORT", port=9999,
            ),
            "mavlink": BlueOSMavlinkEndpointService(enabled=True, base_url=BASE),
        },
    )
    cfg_path = tmp_path / "config.json"
    save_config(cfg, cfg_path)
    return cfg_path


def _systemctl_mock(*, restart_ok: bool = True, active: bool = True) -> MagicMock:
    m = MagicMock()
    m.restart.return_value = CommandResult(0 if restart_ok else 1, "", "" if restart_ok else "boom")
    m.is_active.return_value = active
    return m


@respx.mock
def test_apply_persists_when_all_ok(tmp_path: Path):
    cfg_path = _seed_config(tmp_path)
    respx.get(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=[]))
    respx.post(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=[]))

    mgr = ApplyManager(
        config_path=cfg_path,
        systemctl=_systemctl_mock(),
        backups_dir=tmp_path / "backups",
    )
    cfg, results, ok = mgr.apply("10.0.0.42")
    assert ok is True
    assert cfg.target_ip == "10.0.0.42"
    assert results["xsens"].ok is True
    assert results["starfish"].ok is True
    assert results["mavlink"].ok is True
    # Persisted on disk
    from usv_udp_router.config import load_config
    assert load_config(cfg_path).target_ip == "10.0.0.42"


@respx.mock
def test_apply_does_not_persist_when_critical_fails(tmp_path: Path):
    cfg_path = _seed_config(tmp_path)
    respx.get(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=[]))
    respx.post(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=[]))

    mgr = ApplyManager(
        config_path=cfg_path,
        systemctl=_systemctl_mock(restart_ok=False),
        backups_dir=tmp_path / "backups",
    )
    cfg, results, ok = mgr.apply("10.0.0.42")
    assert ok is False
    assert results["xsens"].ok is False
    # IP not persisted
    from usv_udp_router.config import load_config
    assert load_config(cfg_path).target_ip == "192.168.2.1"


@respx.mock
def test_apply_unchanged_ip_refreshes_updated_at(tmp_path: Path):
    cfg_path = _seed_config(tmp_path)
    respx.get(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=[
        {"name": "USV UDP Surface", "owner": "usv-udp-router",
         "connection_type": "udpout", "place": "192.168.2.1",
         "argument": 14550, "protected": False, "enabled": True},
    ]))

    mgr = ApplyManager(
        config_path=cfg_path,
        systemctl=_systemctl_mock(),
        backups_dir=tmp_path / "backups",
    )
    from usv_udp_router.config import load_config
    before = load_config(cfg_path).updated_at
    cfg, results, ok = mgr.apply("192.168.2.1")
    assert ok is True
    assert results["mavlink"].action == "noop_already_matching"
    assert results["xsens"].action == "noop_active"
    assert cfg.updated_at >= before


@respx.mock
def test_status(tmp_path: Path):
    cfg_path = _seed_config(tmp_path)
    respx.get(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=[]))

    mgr = ApplyManager(
        config_path=cfg_path,
        systemctl=_systemctl_mock(),
        backups_dir=tmp_path / "backups",
    )
    cfg, statuses = mgr.status()
    assert cfg.target_ip == "192.168.2.1"
    assert statuses["xsens"].current_target_ip == "192.168.2.1"
    assert statuses["xsens"].systemd_active is True
    assert statuses["mavlink"].enabled is True
