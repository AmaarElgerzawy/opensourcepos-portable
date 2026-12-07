import json
import logging
import re
import shutil
import threading
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from ospos_launcher import messages
from ospos_launcher.backup import InvalidBackup, auto_backup, export_backup, restore_backup, validate_backup
from ospos_launcher.envfile import render_env, write_env
from ospos_launcher.firstrun import SetupApi, apply_defaults, is_first_run_pending, render_setup_page
from ospos_launcher.mariadb import MariaDb
from ospos_launcher.paths import AppPaths, resolve_root
from ospos_launcher.php import PhpServer, ensure_uploads_link, mirror_newer
from ospos_launcher.ports import pick_port
from ospos_launcher.printing import PrintApi, install_print_override, render_print_settings_page
from ospos_launcher.state import DesktopSettings, Secrets, write_json_atomic
from ospos_launcher.winapi import (
    JobObject,
    SingleInstance,
    bring_existing_window_to_front,
    instance_name,
    remove_download_marks,
    message_box,
    webview2_available,
)

WINDOW_TITLE = "OSPOS"
DEFAULT_DB_PORT = 3307
DEFAULT_PHP_PORT = 8765
VERSION_FILE = "version.json"

log = logging.getLogger("ospos_launcher")


@dataclass
class Deps:
    make_db: Callable[[AppPaths, Any], Any] = MariaDb
    make_php: Callable[[AppPaths, Any], Any] = PhpServer
    pick_port: Callable[[int], int] = pick_port
    write_env: Callable[[Path, str], None] = write_env
    ensure_uploads_link: Callable[[Path, Path], bool] = ensure_uploads_link
    apply_defaults: Callable[[Any], None] = apply_defaults
    auto_backup: Callable[[Any, AppPaths, str], Any] = auto_backup


@dataclass
class Running:
    paths: AppPaths
    db: Any
    php: Any
    secrets: Secrets
    app_version: str
    first_run: bool
    uploads_linked: bool = True
    url: str = field(init=False)
    lock: threading.Lock = field(default_factory=threading.Lock, init=False)

    def __post_init__(self) -> None:
        self.url = self.php.url


def read_app_version(paths: AppPaths) -> str:
    config = paths.ospos / "app" / "Config" / "App.php"
    match = re.search(r"\$application_version\s*=\s*'([^']+)'", config.read_text(encoding="utf-8"))
    return match.group(1) if match else ""


def _versions(app_version: str, db_version: str) -> dict[str, str]:
    return {"app_version": app_version, "mariadb_version": db_version}


def versions_changed(paths: AppPaths, app_version: str, db_version: str) -> bool:
    try:
        recorded = json.loads((paths.data / VERSION_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return True
    return recorded != _versions(app_version, db_version)


def startup(paths: AppPaths, job: Any, app_version: str, deps: Deps | None = None) -> Running:
    deps = deps or Deps()
    paths.ensure_data_dirs()
    secrets = Secrets.load_or_create(paths.secrets_file)
    db = deps.make_db(paths, job)
    php = deps.make_php(paths, job)
    fresh = not db.is_initialized()
    try:
        if fresh:
            db.initialize()
        db.start(deps.pick_port(DEFAULT_DB_PORT))
        db.wait_ready()
        db.bootstrap(secrets)
        db_version = db.server_version()
        if not fresh and versions_changed(paths, app_version, db_version):
            deps.auto_backup(db, paths, "pre-upgrade")
        db.upgrade_if_needed()

        php.port = deps.pick_port(DEFAULT_PHP_PORT)
        deps.write_env(paths.env_file, render_env(db.port, php.port, secrets))
        uploads_linked = deps.ensure_uploads_link(paths.ospos_public, paths.uploads)
        if not uploads_linked:
            log.warning("uploads junction unavailable, syncing %s with data", paths.ospos_public / "uploads")
        php.migrate()
        if fresh:
            deps.apply_defaults(db)
        php.start(php.port)
        php.wait_ready()
    except Exception:
        php.stop()
        db.shutdown()
        raise
    write_json_atomic(paths.data / VERSION_FILE, _versions(app_version, db_version))
    return Running(paths, db, php, secrets, app_version, is_first_run_pending(paths), uploads_linked)


def sync_uploads_to_data(running: Running) -> None:
    if not running.uploads_linked:
        mirror_newer(running.paths.ospos_public / "uploads", running.paths.uploads)


def sync_uploads_from_data(running: Running) -> None:
    if not running.uploads_linked:
        public_uploads = running.paths.ospos_public / "uploads"
        shutil.rmtree(public_uploads, ignore_errors=True)
        shutil.copytree(running.paths.uploads, public_uploads)


def shutdown(running: Running, deps: Deps | None = None) -> None:
    deps = deps or Deps()
    with running.lock:
        try:
            running.php.stop()
        except Exception:
            log.exception("stopping php failed")
        try:
            sync_uploads_to_data(running)
            deps.auto_backup(running.db, running.paths, "close")
        except Exception:
            log.exception("automatic backup on close failed")
        running.db.shutdown()


class LauncherApi:
    def __init__(self, running: Running, print_api: Any) -> None:
        self._setup = SetupApi(running.php, running.paths, running.db.port, running.secrets)
        self._print = print_api

    def set_admin_password(self, password: str, confirm: str) -> dict[str, Any]:
        return self._setup.set_admin_password(password, confirm)

    def print_page(self) -> dict[str, bool]:
        return self._print.print_page()

    def get_settings(self) -> dict[str, Any]:
        return self._print.get_settings()

    def save_settings(self, mode: str, printer: str | None) -> dict[str, Any]:
        return self._print.save_settings(mode, printer)


def exclusive(action: Callable[[Any, Running], None]) -> Callable[[Any, Running], None]:
    def guarded(window: Any, running: Running) -> None:
        if not running.lock.acquire(blocking=False):
            message_box(messages.OPERATION_BUSY)
            return
        try:
            action(window, running)
        finally:
            running.lock.release()

    return guarded


@exclusive
def export_from_menu(window: Any, running: Running) -> None:
    import webview

    selection = window.create_file_dialog(
        webview.SAVE_DIALOG, save_filename=f"OSPOS-backup-{date.today().isoformat()}.zip",
        file_types=("Zip (*.zip)",),
    )
    if not selection:
        return
    target = Path(selection if isinstance(selection, str) else selection[0])
    try:
        sync_uploads_to_data(running)
        export_backup(running.db, running.paths, target, running.app_version)
    except Exception:
        log.exception("backup export failed")
        message_box(messages.BACKUP_FAILED)
        return
    message_box(messages.BACKUP_SAVED.format(path=target))


@exclusive
def restore_from_menu(window: Any, running: Running) -> None:
    import webview

    selection = window.create_file_dialog(webview.OPEN_DIALOG, file_types=("Zip (*.zip)",))
    if not selection:
        return
    source = Path(selection if isinstance(selection, str) else selection[0])
    try:
        validate_backup(source)
    except InvalidBackup:
        message_box(messages.RESTORE_INVALID)
        return
    if not window.create_confirmation_dialog(messages.RESTORE_TITLE, messages.RESTORE_WARNING):
        return
    try:
        sync_uploads_to_data(running)
        restore_backup(running.db, running.php, running.paths, source)
        sync_uploads_from_data(running)
    except Exception:
        log.exception("backup restore failed")
        message_box(messages.RESTORE_FAILED)
        return
    message_box(messages.RESTORE_DONE)
    window.load_url(running.url)


def open_print_settings(print_api: PrintApi) -> None:
    import webview

    webview.create_window(messages.MENU_PRINT_SETTINGS, html=render_print_settings_page(), js_api=print_api,
                          width=380, height=320, resizable=False)


def build_menu(window_ref: list[Any], running: Running, print_api: PrintApi) -> list[Any]:
    from webview.menu import Menu, MenuAction

    return [
        Menu(messages.MENU_BACKUP, [
            MenuAction(messages.MENU_BACKUP_EXPORT, lambda: export_from_menu(window_ref[0], running)),
            MenuAction(messages.MENU_BACKUP_RESTORE, lambda: restore_from_menu(window_ref[0], running)),
        ]),
        MenuAction(messages.MENU_PRINT_SETTINGS, lambda: open_print_settings(print_api)),
    ]


def _run_window(running: Running, settings: DesktopSettings) -> None:
    import webview

    window_ref: list[Any] = []
    print_api = PrintApi(settings, running.paths.settings_file, lambda: window_ref[0], notify=message_box)
    api = LauncherApi(running, print_api)
    if running.first_run:
        window = webview.create_window(WINDOW_TITLE, html=render_setup_page(running.url), js_api=api, maximized=True)
    else:
        window = webview.create_window(WINDOW_TITLE, running.url, js_api=api, maximized=True)
    window_ref.append(window)
    override_installed = threading.Event()

    def on_loaded() -> None:
        if override_installed.is_set():
            return
        override_installed.set()
        try:
            install_print_override(window)
        except Exception:
            log.exception("could not install print override")

    window.events.loaded += on_loaded
    webview.start(gui="edgechromium", private_mode=False, storage_path=str(running.paths.data / "webview"),
                  menu=build_menu(window_ref, running, print_api))


def _run_fallback(running: Running) -> None:
    import tkinter as tk
    from tkinter import ttk

    message_box(messages.WEBVIEW2_MISSING)
    root = tk.Tk()
    root.title(WINDOW_TITLE)
    root.resizable(False, False)
    frame = ttk.Frame(root, padding=16)
    frame.pack()

    def open_browser() -> None:
        webbrowser.open(running.url)

    def show_running() -> None:
        for child in frame.winfo_children():
            child.destroy()
        ttk.Label(frame, text=messages.FALLBACK_RUNNING, justify="right").pack(anchor="e")
        ttk.Button(frame, text=messages.FALLBACK_OPEN, command=open_browser).pack(pady=(12, 0), fill="x")
        open_browser()

    if running.first_run:
        api = SetupApi(running.php, running.paths, running.db.port, running.secrets)
        password, confirm = tk.StringVar(), tk.StringVar()
        error = tk.StringVar()
        ttk.Label(frame, text=messages.SETUP_TITLE, font=("Segoe UI", 12, "bold")).pack(anchor="e")
        ttk.Label(frame, text=messages.SETUP_PASSWORD).pack(anchor="e", pady=(10, 0))
        ttk.Entry(frame, textvariable=password, show="*", justify="right").pack(fill="x")
        ttk.Label(frame, text=messages.SETUP_CONFIRM).pack(anchor="e", pady=(8, 0))
        ttk.Entry(frame, textvariable=confirm, show="*", justify="right").pack(fill="x")
        ttk.Label(frame, textvariable=error, foreground="#b42318").pack(anchor="e", pady=(8, 0))

        def save() -> None:
            result = api.set_admin_password(password.get(), confirm.get())
            if result["ok"]:
                show_running()
            else:
                error.set(result["error"])

        ttk.Button(frame, text=messages.SETUP_SAVE, command=save).pack(fill="x", pady=(8, 0))
    else:
        show_running()
    root.mainloop()


def _configure_logging(paths: AppPaths) -> None:
    handler = logging.FileHandler(paths.logs / "launcher.log", encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    log.addHandler(handler)
    log.setLevel(logging.INFO)


def run() -> int:
    root = resolve_root()
    paths = AppPaths.from_root(root)
    if not paths.is_writable():
        message_box(messages.NOT_WRITABLE)
        return 1
    with SingleInstance(instance_name(root)) as instance:
        if not instance.acquired:
            bring_existing_window_to_front(WINDOW_TITLE)
            return 0
        paths.ensure_data_dirs()
        _configure_logging(paths)
        unblocked = remove_download_marks(root)
        if unblocked:
            log.info("removed download marks from %d files", unblocked)
        deps = Deps()
        job = JobObject()
        try:
            running = startup(paths, job, read_app_version(paths), deps)
        except Exception:
            log.exception("startup failed")
            message_box(messages.STARTUP_FAILED.format(log=paths.logs))
            return 1
        try:
            settings = DesktopSettings.load(paths.settings_file)
            window_opened = False
            if webview2_available():
                try:
                    _run_window(running, settings)
                    window_opened = True
                except Exception:
                    log.exception("desktop window failed, falling back to the browser")
            if not window_opened:
                _run_fallback(running)
        finally:
            shutdown(running, deps)
    return 0
