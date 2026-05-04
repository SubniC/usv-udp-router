from usv_udp_router.adapters.blueos_ping import BlueOSPingBridgeAdapter


def test_stub_apply_returns_not_configured():
    ad = BlueOSPingBridgeAdapter("ping1d", config=None)
    res = ad.apply_target_ip("10.0.0.5")
    assert res.enabled is False
    assert res.ok is None
    assert res.action == "not_configured_yet"
    ad.close()


def test_stub_status_marks_stub():
    ad = BlueOSPingBridgeAdapter("ping1d", config=None)
    s = ad.status()
    assert s.enabled is False
    assert s.extra and s.extra.get("stub") == "true"
    ad.close()


def test_stub_get_current_returns_none():
    ad = BlueOSPingBridgeAdapter("ping1d", config=None)
    assert ad.get_current_target_ip() is None
    ad.close()
