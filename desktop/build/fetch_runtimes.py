import argparse
import hashlib
import json
import shutil
import urllib.request
import zipfile
from pathlib import Path

DESKTOP_DIR = Path(__file__).resolve().parents[1]
VERSIONS_FILE = DESKTOP_DIR / "build" / "versions.json"
VC_RUNTIME_DLLS = ("vcruntime140.dll", "vcruntime140_1.dll", "msvcp140.dll")
SYSTEM32 = Path("C:/Windows/System32")
MARIADB_STRIP = ("include", "mysql-test", "sql-bench")
MARIADB_KEEP_BIN = {
    "mariadbd.exe", "mariadb-install-db.exe", "mariadb.exe", "mariadb-admin.exe",
    "mariadb-dump.exe", "mariadb-upgrade.exe", "mariadb-check.exe", "mysqld.exe",
}


class ChecksumError(Exception):
    pass


def load_versions() -> dict[str, dict[str, str]]:
    return json.loads(VERSIONS_FILE.read_text(encoding="utf-8"))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_verified(url: str, sha256: str, cache_dir: Path) -> Path:
    cache_dir.mkdir(parents=True, exist_ok=True)
    target = cache_dir / url.rsplit("/", 1)[-1]
    if target.exists() and _sha256(target) == sha256.lower():
        return target
    partial = target.with_name(target.name + ".part")
    with urllib.request.urlopen(url, timeout=120) as response, open(partial, "wb") as out:
        shutil.copyfileobj(response, out)
    if _sha256(partial) != sha256.lower():
        partial.unlink()
        target.unlink(missing_ok=True)
        raise ChecksumError(f"checksum mismatch for {url}")
    partial.replace(target)
    return target


def _extract_flat(archive: Path, out_dir: Path) -> None:
    if out_dir.exists():
        shutil.rmtree(out_dir)
    staging = out_dir.with_name(out_dir.name + ".extract")
    if staging.exists():
        shutil.rmtree(staging)
    with zipfile.ZipFile(archive) as zipped:
        zipped.extractall(staging)
    entries = list(staging.iterdir())
    source = entries[0] if len(entries) == 1 and entries[0].is_dir() else staging
    shutil.move(str(source), str(out_dir))
    if staging.exists():
        shutil.rmtree(staging)


def _trim_mariadb(mariadb_dir: Path) -> None:
    for name in MARIADB_STRIP:
        shutil.rmtree(mariadb_dir / name, ignore_errors=True)
    lib = mariadb_dir / "lib"
    if lib.exists():
        for child in lib.iterdir():
            if child.name != "plugin":
                shutil.rmtree(child) if child.is_dir() else child.unlink()
    for pdb in mariadb_dir.rglob("*.pdb"):
        pdb.unlink()
    for item in (mariadb_dir / "bin").iterdir():
        if item.is_file() and item.suffix.lower() != ".dll" and item.name.lower() not in MARIADB_KEEP_BIN:
            item.unlink()


def _copy_vc_runtime(target_dir: Path) -> None:
    for dll in VC_RUNTIME_DLLS:
        shutil.copy2(SYSTEM32 / dll, target_dir / dll)


def fetch_runtimes(cache_dir: Path, out_runtime: Path) -> None:
    versions = load_versions()
    php_zip = download_verified(versions["php"]["url"], versions["php"]["sha256"], cache_dir)
    mariadb_zip = download_verified(versions["mariadb"]["url"], versions["mariadb"]["sha256"], cache_dir)

    php_dir = out_runtime / "php"
    mariadb_dir = out_runtime / "mariadb"
    _extract_flat(php_zip, php_dir)
    _extract_flat(mariadb_zip, mariadb_dir)
    _trim_mariadb(mariadb_dir)

    _copy_vc_runtime(php_dir)
    _copy_vc_runtime(mariadb_dir / "bin")
    shutil.copy2(DESKTOP_DIR / "runtime-config" / "php.ini", php_dir / "php.ini")
    shutil.copy2(DESKTOP_DIR / "runtime-config" / "my.ini", mariadb_dir / "my.ini")
    shutil.copy2(DESKTOP_DIR / "php" / "set_admin_password.php", php_dir / "set_admin_password.php")


def fetch_composer(cache_dir: Path) -> Path:
    composer = load_versions()["composer"]
    return download_verified(composer["url"], composer["sha256"], cache_dir)


def main() -> None:
    parser = argparse.ArgumentParser(description="Download and assemble portable PHP and MariaDB runtimes.")
    parser.add_argument("--cache", type=Path, default=DESKTOP_DIR / ".cache")
    parser.add_argument("--out", type=Path, default=DESKTOP_DIR / ".cache" / "runtime")
    args = parser.parse_args()
    fetch_runtimes(args.cache, args.out)
    fetch_composer(args.cache)


if __name__ == "__main__":
    main()
