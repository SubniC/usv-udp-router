import pytest
from pydantic import ValidationError

from usv_udp_router.models import TargetIPRequest


def test_valid_ipv4():
    assert TargetIPRequest(target_ip="192.168.2.1").target_ip == "192.168.2.1"
    assert TargetIPRequest(target_ip="10.147.18.32").target_ip == "10.147.18.32"


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "   ",
        "not-an-ip",
        "192.168.2.1/24",
        "192.168.2.1:14550",
        "surface.local",
        "::1",
        "2001:db8::1",
        "999.999.999.999",
    ],
)
def test_invalid_ipv4(bad):
    with pytest.raises(ValidationError):
        TargetIPRequest(target_ip=bad)


def test_force_default_false():
    req = TargetIPRequest(target_ip="192.168.2.1")
    assert req.force is False
