from __future__ import annotations

import logging
import os
import re

_SECRET_PATTERNS = [
    re.compile(r"(rtsp://)([^:\s]+):([^@\s]+)@", re.IGNORECASE),
    re.compile(r"(CAM_URL(?:_MAIN|_SUB)?\s*=\s*)(\S+)", re.IGNORECASE),
]


class SecretMaskingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            msg = record.getMessage()
        except Exception:
            return True
        masked = msg
        masked = _SECRET_PATTERNS[0].sub(r"\1***:***@", masked)
        masked = _SECRET_PATTERNS[1].sub(r"\1***", masked)
        if masked != msg:
            record.msg = masked
            record.args = ()
        return True


def configure_logging(level: str | None = None) -> None:
    lvl = (level or os.environ.get("USV_UDP_ROUTER_LOG_LEVEL") or "INFO").upper()
    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    )
    handler.addFilter(SecretMaskingFilter())
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(lvl)
