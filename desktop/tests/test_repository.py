import subprocess
from pathlib import Path

DESKTOP_DIR = Path(__file__).resolve().parents[1]


def test_build_scripts_are_not_git_ignored() -> None:
    for name in ("build.py", "fetch_runtimes.py", "stage_ospos.py", "versions.json"):
        result = subprocess.run(
            ["git", "-C", str(DESKTOP_DIR), "check-ignore", "-q", str(DESKTOP_DIR / "build" / name)],
        )
        assert result.returncode == 1, f"desktop/build/{name} is git-ignored"
