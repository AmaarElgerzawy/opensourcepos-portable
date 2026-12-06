import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest

from conftest import make_app_paths, needs_ospos, needs_runtime
from ospos_launcher.envfile import render_env, write_env
from ospos_launcher.mariadb import MariaDb
from ospos_launcher.paths import AppPaths
from ospos_launcher.php import MigrationError, PhpServer, ensure_uploads_link
from ospos_launcher.ports import pick_port
from ospos_launcher.state import Secrets
from ospos_launcher.winapi import JobObject

pytestmark = [needs_runtime, needs_ospos]


@dataclass
class Stack:
    paths: AppPaths
    db: MariaDb
    php: PhpServer
    secrets: Secrets


@pytest.fixture
def stack(tmp_path: Path) -> Iterator[Stack]:
    paths = make_app_paths(tmp_path / "مجلد تجربة" / "OSPOS Portable", with_ospos=True)
    job = JobObject()
    db = MariaDb(paths, job)
    php = PhpServer(paths, job)
    secrets = Secrets.load_or_create(paths.secrets_file)
    db.initialize()
    db.start(pick_port(3307))
    db.wait_ready()
    db.bootstrap(secrets)
    php.port = pick_port(8765)
    write_env(paths.env_file, render_env(db.port, php.port, secrets))
    ensure_uploads_link(paths.ospos_public, paths.uploads)
    try:
        yield Stack(paths, db, php, secrets)
    finally:
        php.stop()
        db.shutdown()


def test_migrate_creates_schema_and_is_idempotent(stack: Stack) -> None:
    stack.php.migrate()
    assert "ospos_app_config" in stack.db.query("SHOW TABLES")
    stack.php.migrate()


def test_server_serves_login_page(stack: Stack) -> None:
    stack.php.migrate()
    stack.php.start(stack.php.port)
    stack.php.wait_ready()
    with urllib.request.urlopen(stack.php.url + "login", timeout=20) as response:
        body = response.read().decode("utf-8", errors="replace")
    assert 'name="username"' in body
    assert (stack.paths.writable / "session").is_dir()


def test_migrate_raises_when_database_is_down(stack: Stack) -> None:
    stack.db.shutdown()
    with pytest.raises(MigrationError):
        stack.php.migrate()


def test_runs_from_arabic_path_without_8dot3_names(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from ospos_launcher import mariadb as mariadb_module
    from ospos_launcher import php as php_module

    monkeypatch.setattr(php_module, "short_path", str, raising=False)
    monkeypatch.setattr(mariadb_module, "short_path", str, raising=False)
    paths = make_app_paths(tmp_path / "مجلد بدون أسماء قصيرة" / "OSPOS Portable", with_ospos=True)
    job = JobObject()
    db, php = MariaDb(paths, job), PhpServer(paths, job)
    secrets = Secrets.load_or_create(paths.secrets_file)
    db.initialize()
    db.start(pick_port(3307))
    try:
        db.wait_ready()
        db.bootstrap(secrets)
        php.port = pick_port(8765)
        write_env(paths.env_file, render_env(db.port, php.port, secrets))
        ensure_uploads_link(paths.ospos_public, paths.uploads)
        php.migrate()
        php.start(php.port)
        php.wait_ready()
        with urllib.request.urlopen(php.url + "login", timeout=20) as response:
            assert 'name="username"' in response.read().decode("utf-8", errors="replace")
    finally:
        php.stop()
        db.shutdown()
