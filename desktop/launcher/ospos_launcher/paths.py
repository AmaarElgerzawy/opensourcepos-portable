import os
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

WRITABLE_SUBDIRS = ("cache", "logs", "session", "uploads", "debugbar")


@dataclass(frozen=True)
class AppPaths:
    root: Path
    runtime_php: Path
    php_exe: Path
    php_ini: Path
    runtime_mariadb: Path
    mariadb_bin: Path
    my_ini: Path
    ospos: Path
    ospos_public: Path
    env_file: Path
    writable_template: Path
    data: Path
    mysql_data: Path
    writable: Path
    uploads: Path
    backups: Path
    logs: Path
    secrets_file: Path
    settings_file: Path

    @classmethod
    def from_root(cls, root: Path) -> "AppPaths":
        runtime_php = root / "runtime" / "php"
        runtime_mariadb = root / "runtime" / "mariadb"
        ospos = root / "ospos"
        data = root / "data"
        return cls(
            root=root,
            runtime_php=runtime_php,
            php_exe=runtime_php / "php.exe",
            php_ini=runtime_php / "php.ini",
            runtime_mariadb=runtime_mariadb,
            mariadb_bin=runtime_mariadb / "bin",
            my_ini=runtime_mariadb / "my.ini",
            ospos=ospos,
            ospos_public=ospos / "public",
            env_file=ospos / ".env",
            writable_template=ospos / "writable",
            data=data,
            mysql_data=data / "mysql",
            writable=data / "writable",
            uploads=data / "uploads",
            backups=data / "backups",
            logs=data / "logs",
            secrets_file=data / "secrets.json",
            settings_file=data / "desktop-settings.json",
        )

    def ensure_data_dirs(self) -> None:
        for sub in WRITABLE_SUBDIRS:
            (self.writable / sub).mkdir(parents=True, exist_ok=True)
        for directory in (self.uploads / "item_pics", self.backups, self.logs):
            directory.mkdir(parents=True, exist_ok=True)
        self._seed_writable()

    def _seed_writable(self) -> None:
        if not self.writable_template.is_dir():
            return
        for item in self.writable_template.rglob("*"):
            destination = self.writable / item.relative_to(self.writable_template)
            if item.is_dir():
                destination.mkdir(parents=True, exist_ok=True)
            elif not destination.exists():
                destination.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(item, destination)

    def is_writable(self) -> bool:
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryFile(dir=self.root):
                pass
        except OSError:
            return False
        return True


def resolve_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(os.environ["DESKTOP_DEV_ROOT"]).resolve()
