from pathlib import Path

import pytest

from ospos_launcher import app, messages
from ospos_launcher.paths import AppPaths
from ospos_launcher.php import MigrationError
from ospos_launcher.state import DesktopSettings

APP_VERSION = "3.4.4"
DB_VERSION = "11.4.14-MariaDB"


class Recorder:
    def __init__(self) -> None:
        self.calls: list[str] = []


class FakeDb:
    def __init__(self, rec: Recorder, initialized: bool) -> None:
        self.rec = rec
        self._initialized = initialized
        self.port: int | None = None

    def is_initialized(self) -> bool:
        return self._initialized

    def initialize(self) -> None:
        self.rec.calls.append("db.initialize")

    def start(self, port: int) -> None:
        self.port = port
        self.rec.calls.append("db.start")

    def wait_ready(self) -> None:
        self.rec.calls.append("db.wait_ready")

    def bootstrap(self, secrets: object) -> None:
        self.rec.calls.append("db.bootstrap")

    def server_version(self) -> str:
        return DB_VERSION

    def upgrade_if_needed(self) -> bool:
        self.rec.calls.append("db.upgrade_if_needed")
        return False

    def shutdown(self) -> None:
        self.rec.calls.append("db.shutdown")


class FakePhp:
    def __init__(self, rec: Recorder, fail_migrate: bool = False) -> None:
        self.rec = rec
        self.fail_migrate = fail_migrate
        self.port: int | None = None

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}/"

    def migrate(self) -> None:
        self.rec.calls.append("php.migrate")
        if self.fail_migrate:
            raise MigrationError("boom")

    def start(self, port: int) -> None:
        self.port = port
        self.rec.calls.append("php.start")

    def wait_ready(self) -> None:
        self.rec.calls.append("php.wait_ready")

    def stop(self) -> None:
        self.rec.calls.append("php.stop")


def _deps(rec: Recorder, initialized: bool, fail_migrate: bool = False) -> app.Deps:
    return app.Deps(
        make_db=lambda paths, job: FakeDb(rec, initialized),
        make_php=lambda paths, job: FakePhp(rec, fail_migrate),
        pick_port=lambda preferred: preferred,
        write_env=lambda path, content: rec.calls.append("write_env"),
        ensure_uploads_link=lambda public, uploads: rec.calls.append("uploads_link") or True,
        apply_defaults=lambda db: rec.calls.append("apply_defaults"),
        auto_backup=lambda db, paths, reason: rec.calls.append(f"auto_backup:{reason}"),
    )


@pytest.fixture
def paths(tmp_path: Path) -> AppPaths:
    return AppPaths.from_root(tmp_path / "root")


def test_startup_order_first_run(paths: AppPaths) -> None:
    rec = Recorder()
    running = app.startup(paths, None, APP_VERSION, _deps(rec, initialized=False))
    assert rec.calls == [
        "db.initialize", "db.start", "db.wait_ready", "db.bootstrap", "db.upgrade_if_needed",
        "write_env", "uploads_link", "php.migrate", "apply_defaults", "php.start", "php.wait_ready",
    ]
    assert running.url == "http://127.0.0.1:8765/"
    assert running.first_run is True


def test_startup_skips_initialize_and_defaults_on_later_runs(paths: AppPaths) -> None:
    app.startup(paths, None, APP_VERSION, _deps(Recorder(), initialized=False))
    (paths.data / "first-run.done").write_text("done", encoding="utf-8")
    rec = Recorder()
    running = app.startup(paths, None, APP_VERSION, _deps(rec, initialized=True))
    assert "db.initialize" not in rec.calls
    assert "apply_defaults" not in rec.calls
    assert not any(call.startswith("auto_backup") for call in rec.calls)
    assert running.first_run is False


def test_startup_takes_pre_upgrade_backup_when_app_version_changes(paths: AppPaths) -> None:
    app.startup(paths, None, APP_VERSION, _deps(Recorder(), initialized=False))
    rec = Recorder()
    app.startup(paths, None, "3.5.0", _deps(rec, initialized=True))
    assert rec.calls.index("auto_backup:pre-upgrade") < rec.calls.index("db.upgrade_if_needed")
    assert rec.calls.index("auto_backup:pre-upgrade") < rec.calls.index("php.migrate")


def test_startup_failure_stops_started_processes(paths: AppPaths) -> None:
    rec = Recorder()
    with pytest.raises(MigrationError):
        app.startup(paths, None, APP_VERSION, _deps(rec, initialized=True, fail_migrate=True))
    assert rec.calls[-2:] == ["php.stop", "db.shutdown"]


def test_failed_startup_does_not_record_versions(paths: AppPaths) -> None:
    with pytest.raises(MigrationError):
        app.startup(paths, None, APP_VERSION, _deps(Recorder(), initialized=False, fail_migrate=True))
    assert app.versions_changed(paths, APP_VERSION, DB_VERSION)


def test_shutdown_order(paths: AppPaths) -> None:
    rec = Recorder()
    running = app.startup(paths, None, APP_VERSION, _deps(rec, initialized=True))
    rec.calls.clear()
    app.shutdown(running, _deps(rec, initialized=True))
    assert rec.calls == ["php.stop", "auto_backup:close", "db.shutdown"]


def test_shutdown_still_stops_db_when_backup_fails(paths: AppPaths) -> None:
    rec = Recorder()
    running = app.startup(paths, None, APP_VERSION, _deps(rec, initialized=True))
    rec.calls.clear()
    deps = _deps(rec, initialized=True)

    def broken_backup(db: object, paths: AppPaths, reason: str) -> None:
        raise OSError("disk full")

    deps.auto_backup = broken_backup
    app.shutdown(running, deps)
    assert rec.calls == ["php.stop", "db.shutdown"]


def test_read_app_version(tmp_path: Path) -> None:
    config = tmp_path / "ospos" / "app" / "Config" / "App.php"
    config.parent.mkdir(parents=True)
    config.write_text("<?php\n    public string $application_version = '3.4.4-dev';\n", encoding="utf-8")
    assert app.read_app_version(AppPaths.from_root(tmp_path)) == "3.4.4-dev"


def test_run_returns_0_and_focuses_when_already_running(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    focused: list[str] = []
    monkeypatch.setattr(app, "resolve_root", lambda: tmp_path)
    monkeypatch.setattr(app, "bring_existing_window_to_front", lambda title: focused.append(title) or True)
    with app.SingleInstance(app.instance_name(tmp_path)):
        assert app.run() == 0
    assert focused == ["OSPOS"]


def test_run_refuses_unwritable_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    shown: list[str] = []
    monkeypatch.setattr(app, "resolve_root", lambda: tmp_path)
    monkeypatch.setattr(AppPaths, "is_writable", lambda self: False)
    monkeypatch.setattr(app, "message_box", lambda text, title="OSPOS": shown.append(text))
    assert app.run() == 1
    assert shown == [messages.NOT_WRITABLE]


def test_run_reports_startup_failure(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    shown: list[str] = []
    monkeypatch.setattr(app, "resolve_root", lambda: tmp_path)
    monkeypatch.setattr(app, "message_box", lambda text, title="OSPOS": shown.append(text))
    monkeypatch.setattr(app, "read_app_version", lambda paths: APP_VERSION)

    def failing_startup(*args: object, **kwargs: object) -> None:
        raise MigrationError("boom")

    monkeypatch.setattr(app, "startup", failing_startup)
    assert app.run() == 1
    assert shown and str(tmp_path / "data" / "logs") in shown[0]


def test_settings_default_is_dialog() -> None:
    assert DesktopSettings().print_mode == "dialog"


def test_launcher_api_exposes_print_methods(paths: AppPaths) -> None:
    running = app.startup(paths, None, APP_VERSION, _deps(Recorder(), initialized=False))

    class FakePrintApi:
        def print_page(self) -> dict[str, bool]:
            return {"ok": True, "fallback": False}

        def get_settings(self) -> dict[str, object]:
            return {"mode": "dialog"}

        def save_settings(self, mode: str, printer: str | None) -> dict[str, bool]:
            return {"ok": mode == "dialog"}

    api = app.LauncherApi(running, FakePrintApi())
    assert api.print_page() == {"ok": True, "fallback": False}
    assert api.get_settings() == {"mode": "dialog"}
    assert api.save_settings("dialog", None) == {"ok": True}


def test_shutdown_waits_for_running_backup_operation(paths: AppPaths) -> None:
    import threading
    import time

    rec = Recorder()
    running = app.startup(paths, None, APP_VERSION, _deps(rec, initialized=True))
    rec.calls.clear()
    running.lock.acquire()
    worker = threading.Thread(target=app.shutdown, args=(running, _deps(rec, initialized=True)))
    worker.start()
    time.sleep(0.3)
    assert "db.shutdown" not in rec.calls
    running.lock.release()
    worker.join(timeout=5)
    assert rec.calls[-1] == "db.shutdown"


def test_backup_menu_refuses_while_another_operation_runs(paths: AppPaths, monkeypatch: pytest.MonkeyPatch) -> None:
    running = app.startup(paths, None, APP_VERSION, _deps(Recorder(), initialized=True))
    shown: list[str] = []
    monkeypatch.setattr(app, "message_box", lambda text, title="OSPOS": shown.append(text))

    class NoDialogWindow:
        def create_file_dialog(self, *args: object, **kwargs: object) -> None:
            raise AssertionError("dialog must not open while busy")

    with running.lock:
        app.restore_from_menu(NoDialogWindow(), running)
        app.export_from_menu(NoDialogWindow(), running)
    assert shown == [messages.OPERATION_BUSY, messages.OPERATION_BUSY]


def test_fallback_uploads_are_synced_into_data_before_close_backup(paths: AppPaths) -> None:
    rec = Recorder()
    deps = _deps(rec, initialized=True)
    deps.ensure_uploads_link = lambda public, uploads: False
    running = app.startup(paths, None, APP_VERSION, deps)
    assert running.uploads_linked is False
    picture = paths.ospos_public / "uploads" / "item_pics" / "new.png"
    picture.parent.mkdir(parents=True)
    picture.write_bytes(b"pic")
    seen: list[bool] = []
    deps.auto_backup = lambda db, p, reason: seen.append((paths.uploads / "item_pics" / "new.png").exists())
    app.shutdown(running, deps)
    assert seen == [True]


REAL_STARTUP = app.startup


def _fake_running(paths: AppPaths) -> app.Running:
    return REAL_STARTUP(paths, None, APP_VERSION, _deps(Recorder(), initialized=True))


def test_run_unblocks_downloaded_files_before_starting(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    order: list[str] = []
    monkeypatch.setattr(app, "resolve_root", lambda: tmp_path)
    monkeypatch.setattr(app, "read_app_version", lambda paths: APP_VERSION)
    monkeypatch.setattr(app, "remove_download_marks", lambda root: order.append("unblock") or 0)

    def failing_startup(*args: object, **kwargs: object) -> None:
        order.append("startup")
        raise MigrationError("stop here")

    monkeypatch.setattr(app, "startup", failing_startup)
    monkeypatch.setattr(app, "message_box", lambda text, title="OSPOS": None)
    app.run()
    assert order == ["unblock", "startup"]


def test_run_falls_back_to_browser_when_window_cannot_open(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    used: list[str] = []
    paths = AppPaths.from_root(tmp_path)
    paths.ensure_data_dirs()
    monkeypatch.setattr(app, "resolve_root", lambda: tmp_path)
    monkeypatch.setattr(app, "read_app_version", lambda p: APP_VERSION)
    monkeypatch.setattr(app, "startup", lambda *a, **k: _fake_running(paths))
    monkeypatch.setattr(app, "shutdown", lambda running, deps=None: used.append("shutdown"))
    monkeypatch.setattr(app, "webview2_available", lambda: True)
    monkeypatch.setattr(app, "message_box", lambda text, title="OSPOS": used.append("box:" + text[:40]))

    def broken_window(*args: object) -> None:
        raise RuntimeError("Failed to resolve Python.Runtime.Loader.Initialize")

    monkeypatch.setattr(app, "_run_window", broken_window)
    monkeypatch.setattr(app, "_run_fallback", lambda running: used.append("fallback"))
    assert app.run() == 0
    assert used == ["fallback", "shutdown"]
