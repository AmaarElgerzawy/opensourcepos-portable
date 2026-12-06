import json
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import make_app_paths, needs_ospos, needs_runtime
from ospos_launcher.backup import InvalidBackup, RestoreFailed, auto_backup, export_backup, restore_backup, validate_backup
from ospos_launcher.envfile import render_env, write_env
from ospos_launcher.mariadb import MariaDb
from ospos_launcher.paths import AppPaths
from ospos_launcher.php import PhpServer, ensure_uploads_link
from ospos_launcher.ports import pick_port
from ospos_launcher.state import Secrets
from ospos_launcher.winapi import JobObject

SQL = b"CREATE TABLE `ospos_app_config` (`key` varchar(50));\n-- Dump completed on 2026-12-06 20:00:00\n"


class FakeDb:
    def __init__(self, calls: list[str], fail_loads: int = 0, dump_sql: bytes = SQL) -> None:
        self.calls = calls
        self.fail_loads = fail_loads
        self.dump_sql = dump_sql
        self.loaded: list[bytes] = []

    def dump(self, out_file: Path) -> None:
        self.calls.append("db.dump")
        out_file.write_bytes(self.dump_sql)

    def load(self, sql_file: Path) -> None:
        self.calls.append("db.load")
        self.loaded.append(sql_file.read_bytes())
        if self.fail_loads:
            self.fail_loads -= 1
            raise RuntimeError("disk full")


class FakePhp:
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    def migrate(self) -> None:
        self.calls.append("php.migrate")


@pytest.fixture
def paths(tmp_path: Path) -> AppPaths:
    result = AppPaths.from_root(tmp_path / "root")
    result.ensure_data_dirs()
    return result


def _make_zip(path: Path, entries: dict[str, bytes]) -> Path:
    with zipfile.ZipFile(path, "w") as zipped:
        for name, data in entries.items():
            zipped.writestr(name, data)
    return path


def _manifest() -> bytes:
    return json.dumps({"format": "ospos-portable-backup", "version": 1, "created": "x", "app_version": "x"}).encode()


def test_export_then_validate_roundtrip(paths: AppPaths, tmp_path: Path) -> None:
    (paths.uploads / "item_pics" / "a.png").write_bytes(b"img")
    out = tmp_path / "b.zip"
    export_backup(FakeDb([]), paths, out, app_version="3.4.4")
    validate_backup(out)
    with zipfile.ZipFile(out) as zipped:
        assert zipped.read("uploads/item_pics/a.png") == b"img"
        assert json.loads(zipped.read("manifest.json"))["app_version"] == "3.4.4"


def test_validate_rejects_non_zip(tmp_path: Path) -> None:
    bogus = tmp_path / "x.zip"
    bogus.write_bytes(b"not a zip")
    with pytest.raises(InvalidBackup):
        validate_backup(bogus)


def test_validate_rejects_random_zip(tmp_path: Path) -> None:
    with pytest.raises(InvalidBackup):
        validate_backup(_make_zip(tmp_path / "x.zip", {"hello.txt": b"hi"}))


def test_validate_rejects_sql_without_ospos_schema(tmp_path: Path) -> None:
    with pytest.raises(InvalidBackup):
        validate_backup(_make_zip(tmp_path / "x.zip", {"manifest.json": _manifest(), "ospos.sql": b"SELECT 1;"}))


def test_validate_rejects_path_traversal(tmp_path: Path) -> None:
    entries = {"manifest.json": _manifest(), "ospos.sql": SQL, "uploads/../../evil.txt": b"x"}
    with pytest.raises(InvalidBackup):
        validate_backup(_make_zip(tmp_path / "x.zip", entries))


def test_restore_invalid_backup_touches_nothing(paths: AppPaths, tmp_path: Path) -> None:
    calls: list[str] = []
    (paths.uploads / "keep.png").write_bytes(b"keep")
    with pytest.raises(InvalidBackup):
        restore_backup(FakeDb(calls), FakePhp(calls), paths, _make_zip(tmp_path / "x.zip", {"a": b"b"}))
    assert calls == []
    assert (paths.uploads / "keep.png").exists()
    assert not any(paths.backups.iterdir())


def test_restore_takes_safety_backup_then_loads_and_migrates(paths: AppPaths, tmp_path: Path) -> None:
    calls: list[str] = []
    (paths.uploads / "old.png").write_bytes(b"old")
    backup = _make_zip(tmp_path / "x.zip", {"manifest.json": _manifest(), "ospos.sql": SQL, "uploads/item_pics/new.png": b"new"})
    db = FakeDb(calls)
    restore_backup(db, FakePhp(calls), paths, backup)
    assert calls == ["db.dump", "db.load", "php.migrate"]
    assert db.loaded == [SQL]
    assert (paths.uploads / "item_pics" / "new.png").read_bytes() == b"new"
    assert not (paths.uploads / "old.png").exists()
    assert len(list(paths.backups.glob("OSPOS-pre-restore-*.zip"))) == 1


def test_auto_backup_keeps_last_7_per_reason(paths: AppPaths) -> None:
    db = FakeDb([])
    for _ in range(9):
        auto_backup(db, paths, "close")
    auto_backup(db, paths, "pre-restore")
    assert len(list(paths.backups.glob("OSPOS-close-*.zip"))) == 7
    assert len(list(paths.backups.glob("OSPOS-pre-restore-*.zip"))) == 1


@pytest.fixture
def running(tmp_path: Path) -> Iterator[tuple[AppPaths, MariaDb, PhpServer]]:
    app_paths = make_app_paths(tmp_path / "root", with_ospos=True)
    job = JobObject()
    db, php = MariaDb(app_paths, job), PhpServer(app_paths, job)
    secrets = Secrets.load_or_create(app_paths.secrets_file)
    db.initialize()
    db.start(pick_port(3307))
    db.wait_ready()
    db.bootstrap(secrets)
    write_env(app_paths.env_file, render_env(db.port, 8765, secrets))
    ensure_uploads_link(app_paths.ospos_public, app_paths.uploads)
    try:
        php.migrate()
        yield app_paths, db, php
    finally:
        db.shutdown()


@needs_runtime
@needs_ospos
def test_real_export_and_restore_roundtrip(running: tuple[AppPaths, MariaDb, PhpServer], tmp_path: Path) -> None:
    app_paths, db, php = running
    db.query("INSERT INTO ospos_app_config (`key`, value) VALUES ('backup_probe', 'مرحبا')")
    (app_paths.uploads / "item_pics" / "p.png").write_bytes(b"pic")
    out = tmp_path / "OSPOS-backup.zip"
    export_backup(db, app_paths, out, app_version="test")

    db.query("DELETE FROM ospos_app_config WHERE `key`='backup_probe'")
    (app_paths.uploads / "item_pics" / "p.png").unlink()

    restore_backup(db, php, app_paths, out)
    assert db.query("SELECT value FROM ospos_app_config WHERE `key`='backup_probe'").strip() == "مرحبا"
    assert (app_paths.ospos_public / "uploads" / "item_pics" / "p.png").read_bytes() == b"pic"


def test_validate_rejects_truncated_dump(tmp_path: Path) -> None:
    truncated = b"CREATE TABLE `ospos_app_config` (`key` varchar(50));\nINSERT INTO"
    with pytest.raises(InvalidBackup):
        validate_backup(_make_zip(tmp_path / "x.zip", {"manifest.json": _manifest(), "ospos.sql": truncated}))


def test_validate_rejects_corrupted_entry(tmp_path: Path) -> None:
    backup = tmp_path / "x.zip"
    with zipfile.ZipFile(backup, "w", compression=zipfile.ZIP_STORED) as zipped:
        zipped.writestr("manifest.json", _manifest())
        zipped.writestr("ospos.sql", SQL)
        zipped.writestr("uploads/pic.png", b"PICTURE-BYTES-0123456789")
    data = backup.read_bytes()
    backup.write_bytes(data.replace(b"PICTURE-BYTES", b"XXXXXXXXXXXXX"))
    with pytest.raises(InvalidBackup):
        validate_backup(backup)


def test_failed_restore_rolls_back_database_and_uploads(paths: AppPaths, tmp_path: Path) -> None:
    calls: list[str] = []
    current_sql = SQL.replace(b"varchar(50)", b"varchar(51)")
    (paths.uploads / "item_pics" / "current.png").write_bytes(b"current")
    backup = _make_zip(tmp_path / "x.zip", {"manifest.json": _manifest(), "ospos.sql": SQL, "uploads/item_pics/new.png": b"new"})
    db = FakeDb(calls, fail_loads=1, dump_sql=current_sql)
    with pytest.raises(RestoreFailed):
        restore_backup(db, FakePhp(calls), paths, backup)
    assert db.loaded == [SQL, current_sql]
    assert (paths.uploads / "item_pics" / "current.png").read_bytes() == b"current"
    assert not (paths.uploads / "item_pics" / "new.png").exists()
