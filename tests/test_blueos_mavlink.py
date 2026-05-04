import httpx
import pytest
import respx

from usv_udp_router.adapters.blueos_mavlink import BlueOSMavlinkEndpointAdapter
from usv_udp_router.models import BlueOSMavlinkEndpointService

BASE = "http://blueos.test/ardupilot-manager/v1.0"


def _cfg(**over) -> BlueOSMavlinkEndpointService:
    data = dict(
        enabled=True,
        endpoint_name="USV UDP Surface",
        owner="usv-udp-router",
        connection_type="udpout",
        port=14550,
        base_url=BASE,
    )
    data.update(over)
    return BlueOSMavlinkEndpointService(**data)


def _adapter(cfg=None) -> BlueOSMavlinkEndpointAdapter:
    return BlueOSMavlinkEndpointAdapter("mavlink", cfg or _cfg())


@respx.mock
def test_create_when_absent():
    respx.get(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=[]))
    post = respx.post(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=[]))
    with _adapter() as ad:
        res = ad.apply_target_ip("10.0.0.5")
    assert res.ok is True
    assert res.action == "created_blueos_endpoint"
    assert post.called
    body = post.calls[0].request.content
    assert b"\"place\": \"10.0.0.5\"" in body or b"\"place\":\"10.0.0.5\"" in body


@respx.mock
def test_noop_when_matches():
    existing = [{
        "name": "USV UDP Surface", "owner": "usv-udp-router",
        "connection_type": "udpout", "place": "10.0.0.5",
        "argument": 14550, "persistent": True, "enabled": True, "protected": False,
    }]
    respx.get(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=existing))
    post = respx.post(f"{BASE}/endpoints")
    delete = respx.delete(f"{BASE}/endpoints")
    with _adapter() as ad:
        res = ad.apply_target_ip("10.0.0.5")
    assert res.ok is True
    assert res.action == "noop_already_matching"
    assert not post.called
    assert not delete.called


@respx.mock
def test_recreate_when_ip_differs():
    existing = [{
        "name": "USV UDP Surface", "owner": "usv-udp-router",
        "connection_type": "udpout", "place": "192.168.2.1",
        "argument": 14550, "persistent": True, "enabled": True, "protected": False,
    }]
    respx.get(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=existing))
    delete = respx.delete(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=[]))
    post = respx.post(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=[]))
    with _adapter() as ad:
        res = ad.apply_target_ip("10.0.0.5")
    assert res.ok is True
    assert res.action == "recreated_blueos_endpoint"
    assert delete.called
    assert post.called


@respx.mock
def test_refuses_to_touch_owned_protected_endpoint():
    existing = [{
        "name": "USV UDP Surface", "owner": "usv-udp-router",
        "connection_type": "udpout", "place": "192.168.2.1",
        "argument": 14550, "persistent": True, "enabled": True, "protected": True,
    }]
    respx.get(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=existing))
    delete = respx.delete(f"{BASE}/endpoints")
    post = respx.post(f"{BASE}/endpoints")
    with _adapter() as ad:
        res = ad.apply_target_ip("10.0.0.5")
    assert res.ok is False
    assert res.action == "refused_protected"
    assert not delete.called
    assert not post.called


@respx.mock
def test_ignores_endpoints_with_other_owner():
    existing = [
        {"name": "USV UDP Surface", "owner": "someone-else",
         "connection_type": "udpout", "place": "192.168.2.1", "argument": 14550,
         "protected": True, "enabled": True},
    ]
    respx.get(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=existing))
    delete = respx.delete(f"{BASE}/endpoints")
    post = respx.post(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=[]))
    with _adapter() as ad:
        res = ad.apply_target_ip("10.0.0.5")
    # Treated as absent -> creates ours, never touches the foreign one.
    assert res.action == "created_blueos_endpoint"
    assert post.called
    assert not delete.called


@respx.mock
def test_disabled_returns_disabled():
    cfg = _cfg(enabled=False)
    with _adapter(cfg) as ad:
        res = ad.apply_target_ip("10.0.0.5")
    assert res.enabled is False
    assert res.action == "disabled"


@respx.mock
def test_blueos_unreachable():
    respx.get(f"{BASE}/endpoints").mock(side_effect=httpx.ConnectError("nope"))
    with _adapter() as ad:
        res = ad.apply_target_ip("10.0.0.5")
    assert res.ok is False
    assert res.action == "blueos_unreachable"


@respx.mock
def test_dry_run_create_does_not_post():
    respx.get(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=[]))
    post = respx.post(f"{BASE}/endpoints")
    ad = BlueOSMavlinkEndpointAdapter("mavlink", _cfg(), dry_run=True)
    res = ad.apply_target_ip("10.0.0.5")
    ad.close()
    assert res.ok is True
    assert res.action == "dry_run_create"
    assert not post.called


@respx.mock
def test_dry_run_recreate():
    existing = [{
        "name": "USV UDP Surface", "owner": "usv-udp-router",
        "connection_type": "udpout", "place": "192.168.2.1",
        "argument": 14550, "protected": False, "enabled": True,
    }]
    respx.get(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=existing))
    delete = respx.delete(f"{BASE}/endpoints")
    post = respx.post(f"{BASE}/endpoints")
    ad = BlueOSMavlinkEndpointAdapter("mavlink", _cfg(), dry_run=True)
    res = ad.apply_target_ip("10.0.0.5")
    ad.close()
    assert res.action == "dry_run_recreate"
    assert not delete.called
    assert not post.called


@respx.mock
def test_status_present():
    existing = [{
        "name": "USV UDP Surface", "owner": "usv-udp-router",
        "connection_type": "udpout", "place": "10.0.0.5",
        "argument": 14550, "protected": False, "enabled": True,
    }]
    respx.get(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=existing))
    with _adapter() as ad:
        s = ad.status()
    assert s.enabled is True
    assert s.current_target_ip == "10.0.0.5"
    assert s.extra and s.extra.get("present") == "true"


@respx.mock
def test_status_absent():
    respx.get(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=[]))
    with _adapter() as ad:
        s = ad.status()
    assert s.enabled is True
    assert s.current_target_ip is None
    assert s.extra and s.extra.get("present") == "false"


@respx.mock
def test_get_current_target_ip_handles_error():
    respx.get(f"{BASE}/endpoints").mock(side_effect=httpx.ConnectError("nope"))
    with _adapter() as ad:
        assert ad.get_current_target_ip() is None


@respx.mock
def test_disables_blocking_native_endpoint_then_creates_ours():
    """ardupilot-manager auto-recreates GCS Client Link at 192.168.2.1:14550
    on every boot. When our target_ip is different, that endpoint must be
    disabled to avoid duplicate udpout traffic; ours is then created."""
    blocking = {
        "name": "GCS Client Link", "owner": "ardupilot-manager",
        "connection_type": "udpout", "place": "192.168.2.1", "argument": 14550,
        "persistent": True, "protected": False, "enabled": True,
        "__pydantic_initialised__": True,
    }
    respx.get(f"{BASE}/endpoints").mock(
        return_value=httpx.Response(200, json=[blocking])
    )
    delete = respx.delete(f"{BASE}/endpoints").mock(
        return_value=httpx.Response(200, json=[])
    )
    post = respx.post(f"{BASE}/endpoints").mock(
        return_value=httpx.Response(200, json=[])
    )

    with _adapter() as ad:
        res = ad.apply_target_ip("10.0.0.5")

    assert res.ok is True
    assert res.action == "created_blueos_endpoint"
    # First DELETE+POST disables the conflict (enabled=false, no __ keys),
    # second POST creates ours.
    assert delete.call_count == 1
    assert post.call_count == 2
    disable_body = post.calls[0].request.content
    assert b'"enabled": false' in disable_body or b'"enabled":false' in disable_body
    assert b"__pydantic_initialised__" not in disable_body
    create_body = post.calls[1].request.content
    assert b'"place": "10.0.0.5"' in create_body or b'"place":"10.0.0.5"' in create_body


@respx.mock
def test_native_endpoint_already_routes_to_target_skips_creation():
    """If a non-owned endpoint already routes to target_ip on the right
    (type, port), don't create a duplicate of our own."""
    native = {
        "name": "GCS Client Link", "owner": "ardupilot-manager",
        "connection_type": "udpout", "place": "10.0.0.5", "argument": 14550,
        "persistent": True, "protected": False, "enabled": True,
    }
    respx.get(f"{BASE}/endpoints").mock(
        return_value=httpx.Response(200, json=[native])
    )
    delete = respx.delete(f"{BASE}/endpoints")
    post = respx.post(f"{BASE}/endpoints")

    with _adapter() as ad:
        res = ad.apply_target_ip("10.0.0.5")

    assert res.ok is True
    assert res.action == "noop_native_endpoint_routes_target"
    assert not delete.called
    assert not post.called


@respx.mock
def test_native_endpoint_at_target_drops_owned_duplicate():
    """If both a native endpoint and ours route to target_ip, drop ours."""
    ours = {
        "name": "USV UDP Surface", "owner": "usv-udp-router",
        "connection_type": "udpout", "place": "10.0.0.5", "argument": 14550,
        "persistent": True, "protected": False, "enabled": True,
    }
    native = {
        "name": "GCS Client Link", "owner": "ardupilot-manager",
        "connection_type": "udpout", "place": "10.0.0.5", "argument": 14550,
        "persistent": True, "protected": False, "enabled": True,
    }
    respx.get(f"{BASE}/endpoints").mock(
        return_value=httpx.Response(200, json=[ours, native])
    )
    delete = respx.delete(f"{BASE}/endpoints").mock(
        return_value=httpx.Response(200, json=[])
    )
    post = respx.post(f"{BASE}/endpoints")

    with _adapter() as ad:
        res = ad.apply_target_ip("10.0.0.5")

    assert res.ok is True
    assert res.action == "removed_self_native_endpoint_suffices"
    assert delete.call_count == 1
    assert not post.called


@respx.mock
def test_disabled_native_endpoint_is_ignored():
    """A non-owned endpoint with enabled=false generates no traffic and must
    be left alone."""
    sleeping = {
        "name": "GCS Client Link", "owner": "ardupilot-manager",
        "connection_type": "udpout", "place": "192.168.2.1", "argument": 14550,
        "persistent": True, "protected": False, "enabled": False,
    }
    respx.get(f"{BASE}/endpoints").mock(
        return_value=httpx.Response(200, json=[sleeping])
    )
    delete = respx.delete(f"{BASE}/endpoints")
    post = respx.post(f"{BASE}/endpoints").mock(
        return_value=httpx.Response(200, json=[])
    )

    with _adapter() as ad:
        res = ad.apply_target_ip("10.0.0.5")

    assert res.action == "created_blueos_endpoint"
    assert not delete.called
    assert post.call_count == 1


@respx.mock
def test_post_5xx_reports_api_error():
    respx.get(f"{BASE}/endpoints").mock(return_value=httpx.Response(200, json=[]))
    respx.post(f"{BASE}/endpoints").mock(return_value=httpx.Response(500, text="boom"))
    with _adapter() as ad:
        res = ad.apply_target_ip("10.0.0.5")
    assert res.ok is False
    assert res.action == "blueos_api_error"
