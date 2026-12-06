import json
import shutil
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath
from typing import Protocol

from ospos_launcher.paths import AppPaths

BACKUP_FORMAT = "ospos-portable-backup"
BACKUP_VERSION = 1
SQL_NAME = "ospos.sql"
MANIFEST_NAME = "manifest.json"
UPLOADS_PREFIX = "uploads/"
SCHEMA_MARKER = b"CREATE TABLE `ospos_app_config`"
AUTO_BACKUP_KEEP = 7


class InvalidBackup(Exception):
    pass


class Dumper(Protocol):
    def dump(self, out_file: Path) -> None: ...


class Database(Dumper, Protocol):
    def load(self, sql_file: Path) -> None: ...


class Migrator(Protocol):
    def migrate(self) -> None: ...


def export_backup(db: Dumper, paths: AppPaths, out_zip: Path, app_version: str = "") -> None:
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="ospos-backup-") as tmp:
        sql_file = Path(tmp) / SQL_NAME
        db.dump(sql_file)
        partial = out_zip.with_name(out_zip.name + ".part")
        with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
            manifest = {
                "format": BACKUP_FORMAT,
                "version": BACKUP_VERSION,
                "created": datetime.now().isoformat(timespec="seconds"),
                "app_version": app_version,
            }
            zipped.writestr(MANIFEST_NAME, json.dumps(manifest, ensure_ascii=False))
            zipped.write(sql_file, SQL_NAME)
            for file in sorted(paths.uploads.rglob("*")):
                if file.is_file():
                    zipped.write(file, UPLOADS_PREFIX + file.relative_to(paths.uploads).as_posix())
        partial.replace(out_zip)


def _is_safe_upload_member(name: str) -> bool:
    member = PurePosixPath(name)
    return name.startswith(UPLOADS_PREFIX) and ".." not in member.parts and not member.is_absolute() and ":" not in name


def validate_backup(zip_path: Path) -> None:
    try:
        with zipfile.ZipFile(zip_path) as zipped:
            names = zipped.namelist()
            if MANIFEST_NAME not in names or SQL_NAME not in names:
                raise InvalidBackup("missing manifest or database dump")
            manifest = json.loads(zipped.read(MANIFEST_NAME))
            if manifest.get("format") != BACKUP_FORMAT or manifest.get("version") != BACKUP_VERSION:
                raise InvalidBackup("not an OSPOS portable backup")
            with zipped.open(SQL_NAME) as sql:
                if not any(SCHEMA_MARKER in line for line in sql):
                    raise InvalidBackup("database dump has no OSPOS schema")
            for name in names:
                if name not in (MANIFEST_NAME, SQL_NAME) and not _is_safe_upload_member(name):
                    raise InvalidBackup(f"unexpected entry {name}")
    except (zipfile.BadZipFile, OSError, ValueError, KeyError) as error:
        raise InvalidBackup(str(error)) from error


def _replace_uploads(zipped: zipfile.ZipFile, uploads: Path) -> None:
    uploads.mkdir(parents=True, exist_ok=True)
    for child in uploads.iterdir():
        shutil.rmtree(child) if child.is_dir() else child.unlink()
    for info in zipped.infolist():
        if info.filename.startswith(UPLOADS_PREFIX) and not info.is_dir():
            target = uploads / info.filename[len(UPLOADS_PREFIX):]
            target.parent.mkdir(parents=True, exist_ok=True)
            with zipped.open(info) as source, open(target, "wb") as out:
                shutil.copyfileobj(source, out)
    (uploads / "item_pics").mkdir(exist_ok=True)


def restore_backup(db: Database, php: Migrator, paths: AppPaths, zip_path: Path) -> None:
    validate_backup(zip_path)
    auto_backup(db, paths, "pre-restore")
    with tempfile.TemporaryDirectory(prefix="ospos-restore-") as tmp, zipfile.ZipFile(zip_path) as zipped:
        sql_file = Path(tmp) / SQL_NAME
        with zipped.open(SQL_NAME) as source, open(sql_file, "wb") as out:
            shutil.copyfileobj(source, out)
        db.load(sql_file)
        _replace_uploads(zipped, paths.uploads)
    php.migrate()


def auto_backup(db: Dumper, paths: AppPaths, reason: str, keep: int = AUTO_BACKUP_KEEP) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = paths.backups / f"OSPOS-{reason}-{stamp}.zip"
    export_backup(db, paths, target)
    existing = sorted(paths.backups.glob(f"OSPOS-{reason}-*.zip"))
    for old in existing[:-keep]:
        old.unlink()
    return target
