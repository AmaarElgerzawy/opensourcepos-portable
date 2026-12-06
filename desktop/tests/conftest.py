import subprocess
from pathlib import Path

import pytest

from ospos_launcher.paths import AppPaths

CACHE = Path(__file__).resolve().parents[1] / ".cache"
RUNTIME = CACHE / "runtime"
STAGED_OSPOS = CACHE / "ospos"

needs_runtime = pytest.mark.skipif(
    not (RUNTIME / "mariadb" / "bin" / "mariadbd.exe").exists(),
    reason="run desktop/build/fetch_runtimes.py first",
)
needs_ospos = pytest.mark.skipif(
    not (STAGED_OSPOS / "spark").exists(),
    reason="run desktop/build/stage_ospos.py first",
)


def junction(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], check=True, capture_output=True)


def make_app_paths(root: Path, with_ospos: bool = False) -> AppPaths:
    junction(root / "runtime", RUNTIME)
    if with_ospos:
        (root / "ospos").mkdir(parents=True)
        for name in ("app", "vendor"):
            junction(root / "ospos" / name, STAGED_OSPOS / name)
        for name in ("spark", "preload.php"):
            target = STAGED_OSPOS / name
            if target.exists():
                (root / "ospos" / name).write_bytes(target.read_bytes())
        subprocess.run(
            ["robocopy", str(STAGED_OSPOS / "public"), str(root / "ospos" / "public"), "/E", "/NFL", "/NDL", "/NJH", "/NJS"],
            capture_output=True,
        )
    paths = AppPaths.from_root(root)
    paths.ensure_data_dirs()
    return paths
