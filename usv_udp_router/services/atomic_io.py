from __future__ import annotations

import os
import shutil
from datetime import datetime, timezone
from pathlib import Path


def write_atomic(path: str | os.PathLike, content: str, *, encoding: str = "utf-8") -> None:
    """Write file atomically: tmp in same dir + fsync + os.replace."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(f".{target.name}.tmp.{os.getpid()}")
    try:
        with open(tmp, "w", encoding=encoding, newline="\n") as f:
            f.write(content)
            f.flush()
            try:
                os.fsync(f.fileno())
            except OSError:
                pass
        os.replace(tmp, target)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def backup(path: str | os.PathLike, backups_dir: str | os.PathLike) -> Path | None:
    """Copy `path` into `backups_dir` with a UTC timestamp suffix. Returns destination or None."""
    src = Path(path)
    if not src.exists():
        return None
    dst_dir = Path(backups_dir)
    dst_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dst = dst_dir / f"{src.name}.{ts}.bak"
    shutil.copy2(src, dst)
    return dst
