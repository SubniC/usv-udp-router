from pathlib import Path
from unittest.mock import MagicMock

import pytest

from usv_udp_router.adapters.systemd_env import (
    SystemdEnvAdapter,
    get_value,
    parse_env_file,
    render_env_file,
    set_value,
)
from usv_udp_router.models import SystemdEnvService
from usv_udp_router.services.systemctl import CommandResult


SAMPLE_ENV = """\
# Xsens NMEA bridge
UDP_DEST_IP=192.168.2.1
UDP_DEST_PORT=1515
MIRROR_IP=192.168.2.15

# end
"""


def test_parse_preserves_comments_and_blank_lines():
    parsed = parse_env_file(SAMPLE_ENV)
    kinds = [k for k, _, _ in parsed]
    assert kinds.count("other") == 3  # 1 header comment, 1 blank, 1 trailing comment
    assert ("kv", "UDP_DEST_IP", "UDP_DEST_IP=192.168.2.1") in parsed


def test_set_value_roundtrip_preserves_other_lines():
    parsed = parse_env_file(SAMPLE_ENV)
    updated = set_value(parsed, "UDP_DEST_IP", "10.0.0.5")
    rendered = render_env_file(updated)
    assert "UDP_DEST_IP=10.0.0.5" in rendered
    assert "MIRROR_IP=192.168.2.15" in rendered
    assert "# Xsens NMEA bridge" in rendered
    assert "# end" in rendered
    # Order preserved
    assert rendered.index("UDP_DEST_IP") < rendered.index("UDP_DEST_PORT")


def test_set_value_appends_when_missing():
    parsed = parse_env_file("FOO=1\n")
    updated = set_value(parsed, "BAR", "2")
    rendered = render_env_file(updated)
    assert rendered.splitlines()[-1] == "BAR=2"


def test_get_value_strips_quotes():
    parsed = parse_env_file('A="hello world"\nB=\'x\'\n')
    assert get_value(parsed, "A") == "hello world"
    assert get_value(parsed, "B") == "x"


def _make_adapter(tmp_path: Path, *, enabled: bool = True) -> tuple[SystemdEnvAdapter, MagicMock, Path]:
    env_file = tmp_path / "xsens.env"
    env_file.write_text(SAMPLE_ENV, encoding="utf-8")
    cfg = SystemdEnvService(
        enabled=enabled,
        unit="xsens-nmea.service",
        env_file=str(env_file),
        ip_var="UDP_DEST_IP",
        port_var="UDP_DEST_PORT",
        port=1515,
    )
    sysctl = MagicMock()
    sysctl.restart.return_value = CommandResult(0, "", "")
    sysctl.is_active.return_value = True
    adapter = SystemdEnvAdapter(
        "xsens", cfg, systemctl=sysctl, backups_dir=tmp_path / "backups"
    )
    return adapter, sysctl, env_file


def test_apply_changes_ip_and_restarts(tmp_path: Path):
    adapter, sysctl, env_file = _make_adapter(tmp_path)
    res = adapter.apply_target_ip("10.0.0.42")
    assert res.ok is True
    assert res.action == "env_updated_and_service_restarted"
    sysctl.restart.assert_called_once_with("xsens-nmea.service")
    assert "UDP_DEST_IP=10.0.0.42" in env_file.read_text(encoding="utf-8")
    assert "MIRROR_IP=192.168.2.15" in env_file.read_text(encoding="utf-8")


def test_apply_idempotent_no_restart(tmp_path: Path):
    adapter, sysctl, _ = _make_adapter(tmp_path)
    res = adapter.apply_target_ip("192.168.2.1")
    assert res.ok is True
    assert res.action == "noop_active"
    sysctl.restart.assert_not_called()


def test_apply_disabled_returns_disabled(tmp_path: Path):
    adapter, sysctl, _ = _make_adapter(tmp_path, enabled=False)
    res = adapter.apply_target_ip("10.0.0.1")
    assert res.enabled is False
    assert res.action == "disabled"
    sysctl.restart.assert_not_called()


def test_apply_restart_failure_reports_error(tmp_path: Path):
    adapter, sysctl, _ = _make_adapter(tmp_path)
    sysctl.restart.return_value = CommandResult(1, "", "boom")
    res = adapter.apply_target_ip("10.0.0.42")
    assert res.ok is False
    assert res.action == "restart_failed"
    assert "boom" in (res.error or "")


def test_apply_inactive_after_restart(tmp_path: Path):
    adapter, sysctl, _ = _make_adapter(tmp_path)
    sysctl.is_active.return_value = False
    res = adapter.apply_target_ip("10.0.0.42")
    assert res.ok is False
    assert res.action == "env_updated_restart_inactive"


def test_apply_creates_backup_before_change(tmp_path: Path):
    adapter, _, _ = _make_adapter(tmp_path)
    adapter.apply_target_ip("10.0.0.42")
    backups = tmp_path / "backups"
    assert backups.exists()
    assert any(backups.iterdir())


def test_get_current_target_ip(tmp_path: Path):
    adapter, _, _ = _make_adapter(tmp_path)
    assert adapter.get_current_target_ip() == "192.168.2.1"


def test_status_reports_active(tmp_path: Path):
    adapter, _, _ = _make_adapter(tmp_path)
    s = adapter.status()
    assert s.enabled is True
    assert s.current_target_ip == "192.168.2.1"
    assert s.systemd_active is True
