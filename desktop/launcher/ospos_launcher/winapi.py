import ctypes
import winreg
import hashlib
import logging
import os
import subprocess
from ctypes import wintypes
from pathlib import Path
from types import TracebackType

log = logging.getLogger(__name__)

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)

ERROR_ALREADY_EXISTS = 183
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
SYNCHRONIZE = 0x00100000
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
WAIT_TIMEOUT = 0x102
SW_RESTORE = 9
MB_OK = 0x0
MB_ICONINFORMATION = 0x40
MB_RIGHT = 0x80000
MB_RTLREADING = 0x100000

kernel32.CreateMutexW.restype = wintypes.HANDLE
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CreateJobObjectW.restype = wintypes.HANDLE
kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.GetShortPathNameW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
kernel32.GetShortPathNameW.restype = wintypes.DWORD
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.MessageBoxW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]


class _IoCounters(ctypes.Structure):
    _fields_ = [(name, ctypes.c_ulonglong) for name in (
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount",
    )]


class _BasicLimitInformation(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_longlong),
        ("PerJobUserTimeLimit", ctypes.c_longlong),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class _ExtendedLimitInformation(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _BasicLimitInformation),
        ("IoInfo", _IoCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def instance_name(root: Path) -> str:
    digest = hashlib.sha1(str(root).replace("/", "\\").lower().encode("utf-8")).hexdigest()[:16]
    return f"Local\\OSPOS-Portable-{digest}"


class SingleInstance:
    def __init__(self, name: str) -> None:
        self.name = name
        self.acquired = False
        self._handle: int | None = None

    def __enter__(self) -> "SingleInstance":
        self._handle = kernel32.CreateMutexW(None, False, self.name)
        if not self._handle:
            raise ctypes.WinError(ctypes.get_last_error())
        self.acquired = ctypes.get_last_error() != ERROR_ALREADY_EXISTS
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None) -> None:
        if self._handle:
            kernel32.CloseHandle(self._handle)
            self._handle = None


def bring_existing_window_to_front(title: str) -> bool:
    hwnd = user32.FindWindowW(None, title)
    if not hwnd:
        return False
    user32.ShowWindow(hwnd, SW_RESTORE)
    user32.SetForegroundWindow(hwnd)
    return True


class JobObject:
    def __init__(self) -> None:
        self._handle = kernel32.CreateJobObjectW(None, None)
        if not self._handle:
            raise ctypes.WinError(ctypes.get_last_error())
        info = _ExtendedLimitInformation()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(
            self._handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS, ctypes.byref(info), ctypes.sizeof(info)
        ):
            raise ctypes.WinError(ctypes.get_last_error())

    def assign(self, proc: subprocess.Popen) -> None:
        if not kernel32.AssignProcessToJobObject(self._handle, int(proc._handle)):
            raise ctypes.WinError(ctypes.get_last_error())


def spawn(args: list[str], cwd: Path, log_file: Path, job: JobObject, env: dict[str, str] | None = None) -> subprocess.Popen:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    with open(log_file, "ab") as log:
        proc = subprocess.Popen(
            args, cwd=cwd, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    job.assign(proc)
    return proc


def process_alive(pid: int) -> bool:
    handle = kernel32.OpenProcess(SYNCHRONIZE | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    try:
        return kernel32.WaitForSingleObject(handle, 0) == WAIT_TIMEOUT
    finally:
        kernel32.CloseHandle(handle)


def short_path(path: Path) -> str:
    buffer = ctypes.create_unicode_buffer(1024)
    length = kernel32.GetShortPathNameW(str(path), buffer, len(buffer))
    if length == 0 or length > len(buffer):
        return str(path)
    return buffer.value


def message_box(text: str, title: str = "OSPOS") -> None:
    user32.MessageBoxW(None, text, title, MB_OK | MB_ICONINFORMATION | MB_RIGHT | MB_RTLREADING)


WEBVIEW2_RUNTIME_KEY = r"Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}"


def webview2_available() -> bool:
    candidates = (
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\WOW6432Node\{WEBVIEW2_RUNTIME_KEY}"),
        (winreg.HKEY_LOCAL_MACHINE, rf"SOFTWARE\{WEBVIEW2_RUNTIME_KEY}"),
        (winreg.HKEY_CURRENT_USER, rf"SOFTWARE\{WEBVIEW2_RUNTIME_KEY}"),
    )
    for hive, key in candidates:
        try:
            with winreg.OpenKey(hive, key) as handle:
                version, _ = winreg.QueryValueEx(handle, "pv")
        except OSError:
            continue
        if version and str(version) != "0.0.0.0":
            return True
    return False


DOWNLOAD_MARK = ":Zone.Identifier"
SHIPPED_TOP_LEVEL = ("OSPOS.exe", "_internal", "runtime", "ospos")


def remove_download_marks(root: Path) -> int:
    """Strip the internet-zone mark Windows adds when a downloaded zip is extracted.

    .NET Framework refuses to load marked DLLs, so pythonnet fails before any window opens.
    """
    removed = 0
    for name in SHIPPED_TOP_LEVEL:
        top = root / name
        files = [top] if top.is_file() else (path for path in top.rglob("*") if path.is_file())
        for file in files:
            try:
                os.remove(str(file) + DOWNLOAD_MARK)
                removed += 1
            except FileNotFoundError:
                pass
            except OSError:
                log.warning("could not remove download mark from %s", file)
    return removed
