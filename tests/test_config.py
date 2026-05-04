from pathlib import Path

from usv_udp_router.config import default_config, load_config, save_config
from usv_udp_router.models import ConfigModel, SystemdEnvService


def test_default_config_valid():
    cfg = default_config()
    assert cfg.target_ip == "192.168.2.1"
    assert "xsens" in cfg.services
    assert "mavlink" in cfg.services


def test_load_creates_default_when_missing(tmp_path: Path):
    p = tmp_path / "config.json"
    cfg = load_config(p)
    assert p.exists()
    assert isinstance(cfg, ConfigModel)


def test_save_and_reload_roundtrip(tmp_path: Path):
    p = tmp_path / "config.json"
    cfg = default_config()
    save_config(cfg, p)
    cfg2 = load_config(p)
    assert cfg2.target_ip == cfg.target_ip
    assert set(cfg2.services) == set(cfg.services)


def test_save_creates_backup_on_overwrite(tmp_path: Path, monkeypatch):
    backups = tmp_path / "backups"
    monkeypatch.setenv("USV_UDP_ROUTER_BACKUPS", str(backups))
    p = tmp_path / "config.json"
    cfg = default_config()
    save_config(cfg, p)
    save_config(cfg, p)
    assert backups.exists()
    assert any(backups.iterdir())


def test_systemd_env_service_extra_forbidden():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        SystemdEnvService(
            unit="x.service",
            env_file="/tmp/x.env",
            unknown_field="boom",  # type: ignore[call-arg]
        )
