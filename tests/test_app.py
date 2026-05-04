from pathlib import Path
from unittest.mock import MagicMock

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from usv_udp_router.app import create_app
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


@pytest.fixture
def env(tmp_path: Path):
    xsens_env = tmp_path / "xsens.env"
    xsens_env.write_text(
        "UDP_DEST_IP=192.168.2.1\nUDP_DEST_PORT=1515\nMIRROR_IP=192.168.2.15\n",
        encoding="utf-8",
    )
    cfg = ConfigModel(
        target_ip="192.168.2.1",
        updated_at=utcnow(),
        services={
            "xsens": SystemdEnvService(
                enabled=True, unit="xsens-nmea.service", env_file=str(xsens_env),
                ip_var="UDP_DEST_IP", port_var="UDP_DEST_PORT", port=1515,
            ),
            "mavlink": BlueOSMavlinkEndpointService(enabled=True, base_url=BASE),
        },
    )
    cfg_path = tmp_path / "config.json"
    save_config(cfg, cfg_path)

    sysctl = MagicMock()
    sysctl.restart.return_value = CommandResult(0, "", "")
    sysctl.is_active.return_value = True

    mgr = ApplyManager(
        config_path=cfg_path,
        systemctl=sysctl,
        backups_dir=tmp_path / "backups",
    )
    app = create_app(manager=mgr)
    return TestClient(app), cfg_path


def test_get_target_ip(env):
    client, _ = env
    r = client.get("/target-ip")
    assert r.status_code == 200
    assert r.json()["target_ip"] == "192.168.2.1"


def test_post_target_ip_invalid(env):
    client, _ = env
    r = client.post("/target-ip", json={"target_ip": "nope"})
    assert r.status_code == 422


@respx.mock
def test_post_target_ip_success(env):
    client, _ = env
    respx.get(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=[]))
    respx.post(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=[]))

    r = client.post("/target-ip", json={"target_ip": "10.0.0.5"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["changed"] is True
    assert body["target_ip"] == "10.0.0.5"
    assert body["previous_target_ip"] == "192.168.2.1"
    assert body["results"]["xsens"]["ok"] is True
    assert body["results"]["mavlink"]["ok"] is True


def test_post_target_ip_idempotent(env):
    client, _ = env
    r = client.post("/target-ip", json={"target_ip": "192.168.2.1"})
    assert r.status_code == 200
    body = r.json()
    assert body["changed"] is False
    assert body["results"] == {}


@respx.mock
def test_post_target_ip_5xx_when_critical_fails(env, tmp_path: Path):
    client, cfg_path = env
    respx.get(f"{BASE}/endpoints").mock(side_effect=httpx.ConnectError("nope"))

    r = client.post("/target-ip", json={"target_ip": "10.0.0.5"})
    assert r.status_code == 500
    # IP must not have been persisted.
    r2 = client.get("/target-ip")
    assert r2.json()["target_ip"] == "192.168.2.1"


@respx.mock
def test_get_status(env):
    client, _ = env
    respx.get(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=[]))
    r = client.get("/status")
    assert r.status_code == 200
    body = r.json()
    assert body["target_ip"] == "192.168.2.1"
    assert "xsens" in body["services"]
    assert body["services"]["xsens"]["current_target_ip"] == "192.168.2.1"


def _make_video_client(tmp_path: Path, *, variant: str = "main",
                       sysctl=None, video_enabled: bool = True):
    video_env = tmp_path / "video.env"
    video_env.write_text(
        "CAM_URL_MAIN=rtsp://u:p@cam/main\n"
        "CAM_URL_SUB=rtsp://u:p@cam/sub\n"
        f"STREAM_VARIANT={variant}\n"
        "DST_IP=192.168.2.1\nVPORT=5600\nAPORT=5601\n",
        encoding="utf-8",
    )
    cfg = ConfigModel(
        target_ip="192.168.2.1",
        updated_at=utcnow(),
        services={
            "video": SystemdEnvService(
                enabled=video_enabled,
                unit="rtsp2rtp-local.service",
                env_file=str(video_env),
                ip_var="DST_IP",
            ),
        },
    )
    cfg_path = tmp_path / "config.json"
    save_config(cfg, cfg_path)

    if sysctl is None:
        sysctl = MagicMock()
        sysctl.restart.return_value = CommandResult(0, "", "")
        sysctl.is_active.return_value = True

    mgr = ApplyManager(
        config_path=cfg_path, systemctl=sysctl, backups_dir=tmp_path / "b",
    )
    return TestClient(create_app(manager=mgr)), video_env, sysctl


def test_get_video_stream_default_main(tmp_path: Path):
    client, _, _ = _make_video_client(tmp_path, variant="main")
    r = client.get("/video/stream")
    assert r.status_code == 200
    body = r.json()
    assert body["variant"] == "main"
    assert body["available"] == ["main", "sub", "off"]


def test_post_video_stream_switch_to_off_stops_unit(tmp_path: Path):
    sysctl = MagicMock()
    sysctl.stop.return_value = CommandResult(0, "", "")
    sysctl.restart.return_value = CommandResult(0, "", "")
    sysctl.is_active.return_value = False
    client, env_path, sysctl = _make_video_client(tmp_path, variant="main", sysctl=sysctl)
    r = client.post("/video/stream", json={"variant": "off"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["variant"] == "off"
    assert body["ok"] is True
    assert body["action"] == "variant_off_and_service_stopped"
    assert "STREAM_VARIANT=off" in env_path.read_text(encoding="utf-8")
    sysctl.stop.assert_called_once_with("rtsp2rtp-local.service")
    sysctl.restart.assert_not_called()


def test_post_video_stream_off_idempotent_when_inactive(tmp_path: Path):
    sysctl = MagicMock()
    sysctl.is_active.return_value = False
    client, _, sysctl = _make_video_client(tmp_path, variant="off", sysctl=sysctl)
    r = client.post("/video/stream", json={"variant": "off"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["variant"] == "off"
    assert body["ok"] is True
    assert body["action"] == "noop_inactive"
    sysctl.stop.assert_not_called()
    sysctl.restart.assert_not_called()


def test_post_video_stream_off_to_main_restarts_unit(tmp_path: Path):
    client, env_path, sysctl = _make_video_client(tmp_path, variant="off")
    r = client.post("/video/stream", json={"variant": "main"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["variant"] == "main"
    assert body["action"] == "variant_updated_and_service_restarted"
    assert "STREAM_VARIANT=main" in env_path.read_text(encoding="utf-8")
    sysctl.restart.assert_called_once_with("rtsp2rtp-local.service")


def test_post_video_stream_switch_to_sub(tmp_path: Path):
    client, env_path, sysctl = _make_video_client(tmp_path, variant="main")
    r = client.post("/video/stream", json={"variant": "sub"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["variant"] == "sub"
    assert body["ok"] is True
    assert body["action"] == "variant_updated_and_service_restarted"
    assert "STREAM_VARIANT=sub" in env_path.read_text(encoding="utf-8")
    sysctl.restart.assert_called_once_with("rtsp2rtp-local.service")


def test_post_video_stream_idempotent(tmp_path: Path):
    client, _, sysctl = _make_video_client(tmp_path, variant="main")
    r = client.post("/video/stream", json={"variant": "main"})
    assert r.status_code == 200
    body = r.json()
    assert body["variant"] == "main"
    assert body["action"] == "noop_active"
    sysctl.restart.assert_not_called()


def test_post_video_stream_invalid_variant(tmp_path: Path):
    client, _, _ = _make_video_client(tmp_path, variant="main")
    r = client.post("/video/stream", json={"variant": "ultra"})
    assert r.status_code == 422


def test_post_video_stream_restart_failure_returns_500(tmp_path: Path):
    sysctl = MagicMock()
    sysctl.restart.return_value = CommandResult(1, "", "boom")
    sysctl.is_active.return_value = False
    client, _, _ = _make_video_client(tmp_path, variant="main", sysctl=sysctl)
    r = client.post("/video/stream", json={"variant": "sub"})
    assert r.status_code == 500


def test_video_stream_endpoints_409_when_video_not_systemd(tmp_path: Path):
    cfg = ConfigModel(
        target_ip="192.168.2.1",
        updated_at=utcnow(),
        services={},
    )
    cfg_path = tmp_path / "config.json"
    save_config(cfg, cfg_path)
    sysctl = MagicMock()
    mgr = ApplyManager(config_path=cfg_path, systemctl=sysctl, backups_dir=tmp_path / "b")
    client = TestClient(create_app(manager=mgr))
    assert client.get("/video/stream").status_code == 409
    assert client.post("/video/stream", json={"variant": "main"}).status_code == 409


def test_auth_token_required(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("USV_UDP_ROUTER_TOKEN", "s3cr3t")
    xsens_env = tmp_path / "xsens.env"
    xsens_env.write_text("UDP_DEST_IP=1.1.1.1\n", encoding="utf-8")
    cfg = ConfigModel(
        target_ip="1.1.1.1",
        updated_at=utcnow(),
        services={
            "xsens": SystemdEnvService(
                enabled=True, unit="xsens-nmea.service", env_file=str(xsens_env),
                ip_var="UDP_DEST_IP",
            ),
        },
    )
    cfg_path = tmp_path / "config.json"
    save_config(cfg, cfg_path)
    sysctl = MagicMock()
    sysctl.is_active.return_value = True
    sysctl.restart.return_value = CommandResult(0, "", "")
    mgr = ApplyManager(config_path=cfg_path, systemctl=sysctl, backups_dir=tmp_path / "b")
    app = create_app(manager=mgr)
    client = TestClient(app)

    assert client.get("/target-ip").status_code == 401
    assert client.get(
        "/target-ip", headers={"Authorization": "Bearer wrong"}
    ).status_code == 401
    assert client.get(
        "/target-ip", headers={"Authorization": "Bearer s3cr3t"}
    ).status_code == 200
