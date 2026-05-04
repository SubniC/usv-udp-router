from pathlib import Path

from usv_udp_router.services.atomic_io import backup, write_atomic


def test_write_atomic_creates_file(tmp_path: Path):
    target = tmp_path / "sub" / "file.txt"
    write_atomic(target, "hello\n")
    assert target.read_text(encoding="utf-8") == "hello\n"


def test_write_atomic_overwrites(tmp_path: Path):
    target = tmp_path / "f.txt"
    write_atomic(target, "v1\n")
    write_atomic(target, "v2\n")
    assert target.read_text(encoding="utf-8") == "v2\n"


def test_write_atomic_no_tmp_left(tmp_path: Path):
    target = tmp_path / "f.txt"
    write_atomic(target, "x")
    leftovers = [p for p in tmp_path.iterdir() if p.name.startswith(".")]
    assert leftovers == []


def test_backup_missing_returns_none(tmp_path: Path):
    assert backup(tmp_path / "missing", tmp_path / "backups") is None


def test_backup_copies_file(tmp_path: Path):
    src = tmp_path / "config.json"
    src.write_text("{}", encoding="utf-8")
    dst_dir = tmp_path / "backups"
    dst = backup(src, dst_dir)
    assert dst is not None
    assert dst.exists()
    assert dst.read_text(encoding="utf-8") == "{}"
    assert dst.parent == dst_dir
    assert dst.name.startswith("config.json.")
    assert dst.name.endswith(".bak")
