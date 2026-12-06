import os
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from pathlib import Path

from ospos_launcher.paths import AppPaths
from ospos_launcher.ports import HOST
from ospos_launcher.winapi import JobObject, spawn

ROUTER = Path("vendor") / "codeigniter4" / "framework" / "system" / "rewrite.php"
MIGRATION_SUCCESS = "Migrations complete."


class MigrationError(Exception):
    pass


class PhpStartupError(Exception):
    def __init__(self, message: str, log_path: Path) -> None:
        super().__init__(message)
        self.log_path = log_path


def is_junction(path: Path) -> bool:
    return path.is_junction()


def _merge_into(source: Path, target: Path) -> None:
    target.mkdir(parents=True, exist_ok=True)
    for item in source.iterdir():
        destination = target / item.name
        if item.is_dir():
            _merge_into(item, destination)
        elif not destination.exists():
            shutil.move(str(item), str(destination))


def ensure_uploads_link(public_dir: Path, data_uploads: Path) -> bool:
    link = public_dir / "uploads"
    data_uploads.mkdir(parents=True, exist_ok=True)
    if is_junction(link):
        return True
    if link.exists():
        _merge_into(link, data_uploads)
        shutil.rmtree(link)
    result = subprocess.run(
        ["cmd", "/c", "mklink", "/J", str(link), str(data_uploads)],
        capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
    )
    if result.returncode != 0 or not is_junction(link):
        if not link.exists():
            shutil.copytree(data_uploads, link)
        return False
    return True


class PhpServer:
    def __init__(self, paths: AppPaths, job: JobObject) -> None:
        self.paths = paths
        self.job = job
        self.port: int | None = None
        self.log_path = paths.logs / "php.log"
        self._proc: subprocess.Popen | None = None

    def _php(self, cwd: Path) -> list[str]:
        # PHP reads argv in the ANSI codepage, so only ASCII relative paths go on the command line.
        return [str(self.paths.php_exe), "-c", os.path.relpath(self.paths.php_ini, cwd)]

    def migrate(self) -> None:
        result = subprocess.run(
            [*self._php(self.paths.ospos), "spark", "migrate", "-n", "App"],
            cwd=self.paths.ospos, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        output = (result.stdout + result.stderr).decode("utf-8", errors="replace")
        self.paths.logs.mkdir(parents=True, exist_ok=True)
        with open(self.paths.logs / "migrate.log", "a", encoding="utf-8") as log:
            log.write(output)
        # spark exits 0 even when the database is unreachable, so success is read from its output.
        if result.returncode != 0 or MIGRATION_SUCCESS not in output:
            raise MigrationError(output)

    def start(self, port: int) -> None:
        self.port = port
        self._proc = spawn(
            [*self._php(self.paths.ospos_public), "-S", f"{HOST}:{port}", "-t", ".", str(Path("..") / ROUTER)],
            self.paths.ospos_public, self.log_path, self.job,
        )

    @property
    def url(self) -> str:
        return f"http://{HOST}:{self.port}/"

    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def wait_ready(self, timeout: float = 20) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.running():
                raise PhpStartupError("php exited during startup", self.log_path)
            try:
                with urllib.request.urlopen(self.url, timeout=5) as response:
                    if response.status < 500:
                        return
            except urllib.error.HTTPError as error:
                if error.code < 500:
                    return
            except OSError:
                pass
            time.sleep(0.3)
        raise PhpStartupError("php did not become ready", self.log_path)

    def run_script(self, script: Path, env: dict[str, str]) -> subprocess.CompletedProcess:
        return subprocess.run(
            [*self._php(self.paths.runtime_php), os.path.relpath(script, self.paths.runtime_php)],
            env=dict(os.environ, **env), capture_output=True,
            cwd=self.paths.runtime_php, creationflags=subprocess.CREATE_NO_WINDOW,
        )

    def stop(self) -> None:
        if self.running():
            self._proc.terminate()
            try:
                self._proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self._proc.kill()
