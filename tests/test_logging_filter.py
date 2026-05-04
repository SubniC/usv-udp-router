import logging

from usv_udp_router.logging_config import SecretMaskingFilter


def _make_record(msg: str) -> logging.LogRecord:
    return logging.LogRecord(
        name="x", level=logging.INFO, pathname="", lineno=0,
        msg=msg, args=(), exc_info=None,
    )


def test_masks_rtsp_credentials():
    f = SecretMaskingFilter()
    r = _make_record("connecting rtsp://admin:hunter2@10.0.0.1:554/stream")
    f.filter(r)
    assert "hunter2" not in r.getMessage()
    assert "admin" not in r.getMessage()
    assert "***:***@" in r.getMessage()


def test_masks_cam_url_assignment():
    f = SecretMaskingFilter()
    r = _make_record("env CAM_URL=rtsp://u:p@host/stream applied")
    f.filter(r)
    assert "rtsp://u:p@host/stream" not in r.getMessage()
    assert "CAM_URL=***" in r.getMessage()


def test_masks_cam_url_main_and_sub_assignments():
    f = SecretMaskingFilter()
    r = _make_record(
        "loaded CAM_URL_MAIN=rtsp://u:p@host/main and CAM_URL_SUB=rtsp://u:p@host/sub"
    )
    f.filter(r)
    msg = r.getMessage()
    assert "rtsp://u:p@host/main" not in msg
    assert "rtsp://u:p@host/sub" not in msg
    assert "CAM_URL_MAIN=***" in msg
    assert "CAM_URL_SUB=***" in msg


def test_passthrough_for_clean_message():
    f = SecretMaskingFilter()
    r = _make_record("nothing to mask here")
    f.filter(r)
    assert r.getMessage() == "nothing to mask here"
