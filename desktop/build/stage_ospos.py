import argparse
import io
import os
import shutil
import subprocess
import tarfile
import tempfile
from pathlib import Path

from fetch_runtimes import DESKTOP_DIR, fetch_composer

PATHS_ORIGINAL = "public string $writableDirectory = __DIR__ . '/../../writable';"
PATHS_PATCHED = "public string $writableDirectory = __DIR__ . '/../../../data/writable';"
SHIPPED_DIRS = ("app", "public", "vendor", "writable")
SHIPPED_FILES = ("spark", "preload.php", "LICENSE")


class PatchError(Exception):
    pass


def patch_paths(paths_php: Path) -> None:
    text = paths_php.read_text(encoding="utf-8")
    if text.count(PATHS_ORIGINAL) != 1:
        raise PatchError(f"expected exactly one writableDirectory line in {paths_php}")
    paths_php.write_text(text.replace(PATHS_ORIGINAL, PATHS_PATCHED), encoding="utf-8", newline="")


def _export_head(repo: Path, target: Path) -> None:
    archive = subprocess.run(["git", "-C", str(repo), "archive", "--format=tar", "HEAD"], capture_output=True, check=True)
    with tarfile.open(fileobj=io.BytesIO(archive.stdout)) as tar:
        tar.extractall(target, filter="data")


def _run(args: list[str], cwd: Path, env: dict[str, str]) -> None:
    subprocess.run(args, cwd=cwd, env=env, check=True, shell=args[0] == "npm")


def stage_ospos(repo: Path, out: Path, php_exe: Path, composer_phar: Path) -> None:
    with tempfile.TemporaryDirectory(prefix="ospos-stage-") as tmp:
        work = Path(tmp)
        _export_head(repo, work)
        shim_dir = work / ".build-bin"
        shim_dir.mkdir()
        (shim_dir / "composer.bat").write_text(
            f'@"{php_exe}" -c "{php_exe.parent / "php.ini"}" "{composer_phar}" %*\r\n', encoding="utf-8"
        )
        env = dict(os.environ, PATH=os.pathsep.join([str(shim_dir), str(php_exe.parent), os.environ.get("PATH", "")]))
        _run([str(php_exe), "-c", str(php_exe.parent / "php.ini"), str(composer_phar), "install", "--no-dev",
              "--optimize-autoloader", "--no-interaction", "--no-progress"], work, env)
        _run(["npm", "ci", "--no-audit", "--no-fund"], work, env)
        _run(["npm", "run", "build"], work, env)

        if out.exists():
            shutil.rmtree(out)
        out.mkdir(parents=True)
        for name in SHIPPED_DIRS:
            shutil.copytree(work / name, out / name)
        for name in SHIPPED_FILES:
            if (work / name).exists():
                shutil.copy2(work / name, out / name)
    patch_paths(out / "app" / "Config" / "Paths.php")


def main() -> None:
    parser = argparse.ArgumentParser(description="Build a production copy of OSPOS for the portable bundle.")
    parser.add_argument("--repo", type=Path, default=DESKTOP_DIR.parent)
    parser.add_argument("--out", type=Path, default=DESKTOP_DIR / ".cache" / "ospos")
    parser.add_argument("--runtime", type=Path, default=DESKTOP_DIR / ".cache" / "runtime")
    parser.add_argument("--cache", type=Path, default=DESKTOP_DIR / ".cache")
    args = parser.parse_args()
    stage_ospos(args.repo, args.out, args.runtime / "php" / "php.exe", fetch_composer(args.cache))


if __name__ == "__main__":
    main()
