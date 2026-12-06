import argparse
import shutil
import subprocess
import sys
from pathlib import Path

from fetch_runtimes import DESKTOP_DIR, fetch_composer, fetch_runtimes
from stage_ospos import stage_ospos

REPO_DIR = DESKTOP_DIR.parent
CACHE_DIR = DESKTOP_DIR / ".cache"
DIST_DIR = REPO_DIR / "dist"
BUNDLE_NAME = "OSPOS-Portable"

REQUIRED_PATHS = (
    "OSPOS.exe",
    "_internal/",
    "README-AR.txt",
    "runtime/php/php.exe",
    "runtime/php/php.ini",
    "runtime/php/set_admin_password.php",
    "runtime/mariadb/bin/mariadbd.exe",
    "runtime/mariadb/bin/mysqld.exe",
    "runtime/mariadb/bin/mariadb-install-db.exe",
    "runtime/mariadb/my.ini",
    "ospos/spark",
    "ospos/app/Config/Paths.php",
    "ospos/public/index.php",
    "ospos/vendor/autoload.php",
    "ospos/writable/uploads/importCustomers.csv",
)
FORBIDDEN_PATHS = ("data", "ospos/.env")


class LayoutError(Exception):
    pass


def assert_layout(bundle: Path) -> None:
    missing = [relative for relative in REQUIRED_PATHS if not (bundle / relative.rstrip("/")).exists()]
    if missing:
        raise LayoutError(f"missing from bundle: {', '.join(missing)}")
    leaked = [relative for relative in FORBIDDEN_PATHS if (bundle / relative).exists()]
    if leaked:
        raise LayoutError(f"must not ship: {', '.join(leaked)}")
    paths_php = bundle / "ospos" / "app" / "Config" / "Paths.php"
    if "'/../../../data/writable'" not in paths_php.read_text(encoding="utf-8"):
        raise LayoutError("ospos/app/Config/Paths.php is not patched to data/writable")


def git_version() -> str:
    result = subprocess.run(["git", "-C", str(REPO_DIR), "describe", "--tags", "--always"],
                            capture_output=True, text=True, check=True)
    return result.stdout.strip()


def run_pyinstaller(work_dir: Path) -> Path:
    subprocess.run(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean",
         "--distpath", str(work_dir / "dist"), "--workpath", str(work_dir / "work"),
         str(DESKTOP_DIR / "launcher" / "OSPOS.spec")],
        check=True,
    )
    return work_dir / "dist" / "OSPOS"


def assemble(launcher_dir: Path, runtime: Path, ospos: Path, bundle: Path) -> None:
    if (bundle / "data").exists():
        raise LayoutError(f"{bundle / 'data'} holds user data; move it out before rebuilding")
    if bundle.exists():
        shutil.rmtree(bundle)
    shutil.copytree(launcher_dir, bundle)
    shutil.copytree(runtime, bundle / "runtime")
    shutil.copytree(ospos, bundle / "ospos")
    shutil.copy2(DESKTOP_DIR / "README-AR.txt", bundle / "README-AR.txt")


def build(version: str) -> Path:
    runtime = CACHE_DIR / "runtime"
    ospos = CACHE_DIR / "ospos"
    fetch_runtimes(CACHE_DIR, runtime)
    stage_ospos(REPO_DIR, ospos, runtime / "php" / "php.exe", fetch_composer(CACHE_DIR))
    launcher_dir = run_pyinstaller(CACHE_DIR / "pyinstaller")

    bundle = DIST_DIR / BUNDLE_NAME
    assemble(launcher_dir, runtime, ospos, bundle)
    assert_layout(bundle)
    archive = shutil.make_archive(str(DIST_DIR / f"{BUNDLE_NAME}-{version}"), "zip", DIST_DIR, BUNDLE_NAME)
    return Path(archive)


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the portable OSPOS Windows bundle.")
    parser.add_argument("--version", default=None)
    args = parser.parse_args()
    archive = build(args.version or git_version())
    print(f"{archive} ({archive.stat().st_size / 1_048_576:.0f} MB)")


if __name__ == "__main__":
    main()
