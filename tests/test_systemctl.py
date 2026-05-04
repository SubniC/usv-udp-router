from unittest.mock import patch

import pytest

from usv_udp_router.services.systemctl import (
    CommandResult,
    Systemctl,
    SystemctlError,
)


class FakeProc:
    def __init__(self, rc: int = 0, stdout: str = "", stderr: str = ""):
        self.returncode = rc
        self.stdout = stdout
        self.stderr = stderr


def test_build_without_sudo():
    sc = Systemctl(use_sudo=False, binary="/bin/systemctl")
    assert sc._build("restart", "x.service") == ["/bin/systemctl", "restart", "x.service"]


def test_build_with_sudo():
    sc = Systemctl(use_sudo=True, binary="/bin/systemctl", sudo_binary="/usr/bin/sudo")
    assert sc._build("restart", "x.service") == [
        "/usr/bin/sudo", "-n", "/bin/systemctl", "restart", "x.service",
    ]


def test_is_active_true():
    sc = Systemctl(binary="/bin/systemctl")
    with patch("subprocess.run", return_value=FakeProc(0, "active\n", "")):
        assert sc.is_active("x.service") is True


def test_is_active_false():
    sc = Systemctl(binary="/bin/systemctl")
    with patch("subprocess.run", return_value=FakeProc(3, "inactive\n", "")):
        assert sc.is_active("x.service") is False


def test_restart_returns_result():
    sc = Systemctl(binary="/bin/systemctl")
    with patch("subprocess.run", return_value=FakeProc(0, "", "")):
        r = sc.restart("x.service")
    assert isinstance(r, CommandResult)
    assert r.ok


def test_timeout_raises():
    import subprocess as sp
    sc = Systemctl(binary="/bin/systemctl", timeout=0.1)
    with patch("subprocess.run", side_effect=sp.TimeoutExpired(cmd="x", timeout=0.1)):
        with pytest.raises(SystemctlError):
            sc.restart("x.service")


def test_binary_not_found_raises():
    sc = Systemctl(binary="/nope/systemctl")
    with patch("subprocess.run", side_effect=FileNotFoundError()):
        with pytest.raises(SystemctlError):
            sc.daemon_reload()
