import socket
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import make_app_paths, needs_runtime
from ospos_launcher.mariadb import DbCommandError, MariaDb, StartupError
from ospos_launcher.ports import pick_port
from ospos_launcher.state import Secrets
from ospos_launcher.winapi import JobObject

pytestmark = needs_runtime


@pytest.fixture
def arabic_root(tmp_path: Path) -> Path:
    return tmp_path / "سطح المكتب" / "OSPOS Portable"


def test_full_lifecycle_in_arabic_path(arabic_root: Path) -> None:
    paths = make_app_paths(arabic_root)
    db = MariaDb(paths, JobObject())
    assert not db.is_initialized()
    db.initialize()
    assert db.is_initialized()
    port = pick_port(3307)
    secrets = Secrets("pw_1-abc", "k")
    db.start(port)
    try:
        db.wait_ready()
        db.bootstrap(secrets)
        db.bootstrap(secrets)
        assert db.query("SELECT @@collation_database").strip().endswith("utf8mb4_unicode_520_ci")
        assert db.query("SELECT CURRENT_USER()").strip().endswith("ospos@127.0.0.1")
        db.upgrade_if_needed()
        assert db.upgrade_if_needed() is False
    finally:
        db.shutdown()
    assert not db.running()

    db.start(port)
    try:
        db.wait_ready()
        assert db.query("SELECT 1").strip().endswith("1")
    finally:
        db.shutdown()


def test_root_has_password_after_bootstrap(tmp_path: Path) -> None:
    paths = make_app_paths(tmp_path / "root")
    db = MariaDb(paths, JobObject())
    db.initialize()
    db.start(pick_port(3307))
    try:
        db.wait_ready()
        db.bootstrap(Secrets("pw_2-abc", "k"))
        assert db.query("SELECT COUNT(*) FROM mysql.global_priv WHERE User='root' AND JSON_VALUE(Priv, '$.authentication_string') = ''", user="root").strip().endswith("0")
        assert db.query("SELECT COUNT(*) FROM mysql.global_priv WHERE User='root' AND Host NOT IN ('localhost','127.0.0.1','::1')", user="root").strip().endswith("0")
    finally:
        db.shutdown()


def test_wait_ready_raises_with_log_path_when_port_taken(tmp_path: Path) -> None:
    paths = make_app_paths(tmp_path / "root")
    db = MariaDb(paths, JobObject())
    db.initialize()
    with socket.socket() as busy:
        busy.bind(("127.0.0.1", 0))
        busy.listen()
        db.start(busy.getsockname()[1])
        with pytest.raises(StartupError) as error:
            db.wait_ready(timeout=20)
    assert error.value.log_path == paths.logs / "mariadb.log"
    db.shutdown(timeout=5)


@pytest.fixture
def bootstrapped(tmp_path: Path) -> Iterator[tuple[MariaDb, Secrets, Path]]:
    paths = make_app_paths(tmp_path / "root")
    db = MariaDb(paths, JobObject())
    secrets = Secrets.load_or_create(paths.secrets_file)
    db.initialize()
    db.start(pick_port(3307))
    try:
        db.wait_ready()
        db.bootstrap(secrets)
        yield db, secrets, paths.data
    finally:
        db.shutdown()


def test_root_uses_its_own_password(bootstrapped: tuple[MariaDb, Secrets, Path]) -> None:
    db, secrets, _ = bootstrapped
    assert db.query("SELECT 1", user="root").strip().endswith("1")
    db.set_passwords(Secrets(secrets.db_password, secrets.encryption_key, secrets.db_password))
    with pytest.raises(DbCommandError):
        db.query("SELECT 1", user="root")


def test_secure_file_priv_is_confined(bootstrapped: tuple[MariaDb, Secrets, Path]) -> None:
    db, _, data = bootstrapped
    assert "mysql-files" in db.query("SELECT @@secure_file_priv")


def test_load_cannot_write_files(bootstrapped: tuple[MariaDb, Secrets, Path], tmp_path: Path) -> None:
    db, _, _ = bootstrapped
    target = tmp_path / "evil.txt"
    sql = tmp_path / "evil.sql"
    sql.write_text(f"CREATE TABLE t (a INT);\nSELECT 1 INTO OUTFILE '{target.as_posix()}';\n", encoding="utf-8")
    with pytest.raises(DbCommandError):
        db.load(sql)
    assert not target.exists()


def test_wait_ready_allows_long_crash_recovery() -> None:
    import inspect

    assert inspect.signature(MariaDb.wait_ready).parameters["timeout"].default >= 180
