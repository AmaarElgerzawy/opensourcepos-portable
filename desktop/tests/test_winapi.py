import subprocess
import sys
import time
from pathlib import Path

from ospos_launcher.winapi import JobObject, SingleInstance, instance_name, process_alive, short_path, spawn

LAUNCHER_DIR = Path(__file__).resolve().parents[1] / "launcher"

HELPER = """
import sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from ospos_launcher.winapi import JobObject, spawn
job = JobObject()
child = spawn([sys.executable, "-c", "import time; time.sleep(60)"], Path(sys.argv[2]), Path(sys.argv[2]) / "child.log", job)
print(child.pid, flush=True)
"""


def test_second_single_instance_is_not_acquired(tmp_path: Path) -> None:
    name = instance_name(tmp_path)
    with SingleInstance(name) as first, SingleInstance(name) as second:
        assert first.acquired
        assert not second.acquired


def test_single_instance_released_after_exit(tmp_path: Path) -> None:
    name = instance_name(tmp_path)
    with SingleInstance(name) as first:
        assert first.acquired
    with SingleInstance(name) as again:
        assert again.acquired


def test_instance_name_is_case_insensitive_per_root() -> None:
    assert instance_name(Path("C:/X/OSPOS")) == instance_name(Path("c:/x/ospos"))
    assert instance_name(Path("C:/X/OSPOS")) != instance_name(Path("C:/Y/OSPOS"))


def test_job_object_kills_child_when_launcher_dies(tmp_path: Path) -> None:
    result = subprocess.run(
        [sys.executable, "-c", HELPER, str(LAUNCHER_DIR), str(tmp_path)],
        capture_output=True, text=True, timeout=30, check=True,
    )
    child_pid = int(result.stdout.strip())
    deadline = time.monotonic() + 5
    while process_alive(child_pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not process_alive(child_pid)


def test_spawn_appends_output_to_log(tmp_path: Path) -> None:
    log = tmp_path / "out.log"
    proc = spawn([sys.executable, "-c", "print('hello')"], tmp_path, log, JobObject())
    proc.wait(timeout=10)
    assert "hello" in log.read_text(encoding="utf-8", errors="replace")


def test_short_path_of_arabic_dir_points_to_same_dir(tmp_path: Path) -> None:
    arabic = tmp_path / "سطح المكتب"
    arabic.mkdir()
    (arabic / "marker.txt").write_text("x", encoding="utf-8")
    assert (Path(short_path(arabic)) / "marker.txt").exists()
