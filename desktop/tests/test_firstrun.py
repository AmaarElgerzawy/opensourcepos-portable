import http.cookiejar
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Iterator
from pathlib import Path

import pytest

from conftest import make_app_paths, needs_ospos, needs_runtime
from ospos_launcher.envfile import render_env, write_env
from ospos_launcher.firstrun import SetupApi, apply_defaults, is_first_run_pending, render_setup_page
from ospos_launcher.mariadb import MariaDb
from ospos_launcher.paths import AppPaths
from ospos_launcher.php import PhpServer, ensure_uploads_link
from ospos_launcher.ports import pick_port
from ospos_launcher.state import Secrets
from ospos_launcher.winapi import JobObject


class FakePhp:
    def __init__(self, returncode: int = 0) -> None:
        self.returncode = returncode
        self.calls: list[tuple[Path, dict[str, str]]] = []

    def run_script(self, script: Path, env: dict[str, str]) -> subprocess.CompletedProcess:
        self.calls.append((script, env))
        return subprocess.CompletedProcess([], self.returncode, b"", b"")


def _api(tmp_path: Path, php: FakePhp) -> tuple[SetupApi, AppPaths]:
    paths = AppPaths.from_root(tmp_path)
    paths.ensure_data_dirs()
    return SetupApi(php, paths, 3307, Secrets("dbpw", "k")), paths


@pytest.mark.parametrize(("password", "confirm", "ok"), [
    ("abc12345", "abc12345", True),
    ("abc12345", "abc12346", False),
    ("short", "short", False),
    ("pointofsale", "pointofsale", False),
])
def test_set_admin_password_validation(tmp_path: Path, password: str, confirm: str, ok: bool) -> None:
    api, _ = _api(tmp_path, FakePhp())
    assert api.set_admin_password(password, confirm)["ok"] is ok


def test_set_admin_password_passes_credentials_via_env(tmp_path: Path) -> None:
    php = FakePhp()
    api, paths = _api(tmp_path, php)
    api.set_admin_password("abc12345", "abc12345")
    script, env = php.calls[0]
    assert script == paths.runtime_php / "set_admin_password.php"
    assert env == {
        "OSPOS_DB_HOST": "127.0.0.1", "OSPOS_DB_PORT": "3307", "OSPOS_DB_USER": "ospos",
        "OSPOS_DB_PASS": "dbpw", "OSPOS_NEW_PASSWORD": "abc12345",
    }


def test_first_run_marker_written_only_on_success(tmp_path: Path) -> None:
    api, paths = _api(tmp_path, FakePhp(returncode=4))
    assert is_first_run_pending(paths)
    assert api.set_admin_password("abc12345", "abc12345")["ok"] is False
    assert is_first_run_pending(paths)

    api, paths = _api(tmp_path, FakePhp())
    assert api.set_admin_password("abc12345", "abc12345")["ok"] is True
    assert not is_first_run_pending(paths)


def test_render_setup_page_embeds_url_safely() -> None:
    page = render_setup_page('http://127.0.0.1:8765/"</script>')
    assert 'dir="rtl"' in page
    assert "</script>\"" not in page
    assert "\\u003c/script\\u003e" in page or "<\\/script>" in page


def _login(url: str, username: str, password: str) -> str:
    class NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args: object, **kwargs: object) -> None:
            return None

    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar), NoRedirect())
    opener.open(url + "login", timeout=20).read()
    data = urllib.parse.urlencode({"username": username, "password": password}).encode()
    try:
        response = opener.open(url + "login", data=data, timeout=20)
        return str(response.status)
    except urllib.error.HTTPError as error:
        return f"{error.code} {error.headers.get('Location', '')}"


@pytest.fixture
def running(tmp_path: Path) -> Iterator[tuple[AppPaths, MariaDb, PhpServer, Secrets]]:
    paths = make_app_paths(tmp_path / "root", with_ospos=True)
    job = JobObject()
    db, php = MariaDb(paths, job), PhpServer(paths, job)
    secrets = Secrets.load_or_create(paths.secrets_file)
    db.initialize()
    db.start(pick_port(3307))
    db.wait_ready()
    db.bootstrap(secrets)
    php.port = pick_port(8765)
    write_env(paths.env_file, render_env(db.port, php.port, secrets))
    ensure_uploads_link(paths.ospos_public, paths.uploads)
    try:
        php.migrate()
        php.start(php.port)
        php.wait_ready()
        yield paths, db, php, secrets
    finally:
        php.stop()
        db.shutdown()


@needs_runtime
@needs_ospos
def test_defaults_and_new_admin_password_work_end_to_end(running: tuple[AppPaths, MariaDb, PhpServer, Secrets]) -> None:
    paths, db, php, secrets = running
    apply_defaults(db)
    assert db.query("SELECT value FROM ospos_app_config WHERE `key`='language_code'").strip() == "ar-EG"
    assert db.query("SELECT value FROM ospos_app_config WHERE `key`='language'").strip() == "arabic"

    result = SetupApi(php, paths, db.port, secrets).set_admin_password("abc12345", "abc12345")
    assert result["ok"] is True
    assert _login(php.url, "admin", "abc12345").startswith("30")
    assert "home" in _login(php.url, "admin", "abc12345")
    assert "home" not in _login(php.url, "admin", "pointofsale")


def test_set_admin_password_refused_after_setup(tmp_path: Path) -> None:
    php = FakePhp()
    api, _ = _api(tmp_path, php)
    assert api.set_admin_password("abc12345", "abc12345")["ok"] is True
    assert api.set_admin_password("other1234", "other1234")["ok"] is False
    assert len(php.calls) == 1


def _get_as(url: str, username: str, password: str, page: str) -> int:
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.open(url + "login", timeout=20).read()
    data = urllib.parse.urlencode({"username": username, "password": password}).encode()
    opener.open(url + "login", data=data, timeout=20).read()
    try:
        return opener.open(url + page, timeout=60).status
    except urllib.error.HTTPError as error:
        return error.code


@needs_runtime
@needs_ospos
def test_config_page_renders_for_admin(running: tuple[AppPaths, MariaDb, PhpServer, Secrets]) -> None:
    _, _, php, _ = running
    assert _get_as(php.url, "admin", "pointofsale", "config") == 200
