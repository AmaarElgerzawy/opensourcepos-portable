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
DUMP_TRAILER = b"-- Dump completed"
AUTO_BACKUP_KEEP = 7


class InvalidBackup(Exception):
    pass


class RestoreFailed(Exception):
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
            if zipped.testzip() is not None:
                raise InvalidBackup("corrupted entry in backup")
            has_schema = False
            tail = b""
            with zipped.open(SQL_NAME) as sql:
                for line in sql:
                    has_schema = has_schema or SCHEMA_MARKER in line
                    if line.strip():
                        tail = line
            if not has_schema:
                raise InvalidBackup("database dump has no OSPOS schema")
            if not tail.startswith(DUMP_TRAILER):
                raise InvalidBackup("database dump is incomplete")
            for name in names:
                if name not in (MANIFEST_NAME, SQL_NAME) and not _is_safe_upload_member(name):
                    raise InvalidBackup(f"unexpected entry {name}")
    except (zipfile.BadZipFile, OSError, ValueError, KeyError) as error:
        raise InvalidBackup(str(error)) from error


def _extract(zip_path: Path, target: Path) -> tuple[Path, Path]:
    sql_file = target / SQL_NAME
    uploads = target / "uploads"
    uploads.mkdir(parents=True)
    with zipfile.ZipFile(zip_path) as zipped:
        with zipped.open(SQL_NAME) as source, open(sql_file, "wb") as out:
            shutil.copyfileobj(source, out)
        for info in zipped.infolist():
            if info.filename.startswith(UPLOADS_PREFIX) and not info.is_dir():
                destination = uploads / info.filename[len(UPLOADS_PREFIX):]
                destination.parent.mkdir(parents=True, exist_ok=True)
                with zipped.open(info) as source, open(destination, "wb") as out:
                    shutil.copyfileobj(source, out)
    (uploads / "item_pics").mkdir(exist_ok=True)
    return sql_file, uploads


def _replace_uploads(source: Path, uploads: Path) -> None:
    uploads.mkdir(parents=True, exist_ok=True)
    for child in uploads.iterdir():
        shutil.rmtree(child) if child.is_dir() else child.unlink()
    shutil.copytree(source, uploads, dirs_exist_ok=True)


def _apply(db: Database, php: Migrator, sql_file: Path, uploads_source: Path, uploads: Path) -> None:
    db.load(sql_file)
    _replace_uploads(uploads_source, uploads)
    php.migrate()


def restore_backup(db: Database, php: Migrator, paths: AppPaths, zip_path: Path) -> None:
    validate_backup(zip_path)
    safety = auto_backup(db, paths, "pre-restore")
    with tempfile.TemporaryDirectory(prefix="ospos-restore-") as tmp:
        incoming_sql, incoming_uploads = _extract(zip_path, Path(tmp) / "incoming")
        try:
            _apply(db, php, incoming_sql, incoming_uploads, paths.uploads)
        except Exception as error:
            safety_sql, safety_uploads = _extract(safety, Path(tmp) / "safety")
            try:
                _apply(db, php, safety_sql, safety_uploads, paths.uploads)
            except Exception as rollback_error:
                raise RestoreFailed(f"restore and rollback failed; safety copy: {safety}") from rollback_error
            raise RestoreFailed(f"restore failed and was rolled back: {error}") from error


def auto_backup(db: Dumper, paths: AppPaths, reason: str, keep: int = AUTO_BACKUP_KEEP) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    target = paths.backups / f"OSPOS-{reason}-{stamp}.zip"
    export_backup(db, paths, target)
    existing = sorted(paths.backups.glob(f"OSPOS-{reason}-*.zip"))
    for old in existing[:-keep]:
        old.unlink()
    return target
