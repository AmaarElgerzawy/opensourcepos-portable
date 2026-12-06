import socket
from pathlib import Path

import pytest

from conftest import make_app_paths, needs_runtime
from ospos_launcher.mariadb import MariaDb, StartupError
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
