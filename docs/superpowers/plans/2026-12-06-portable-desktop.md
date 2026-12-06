# OSPOS Portable Desktop Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a portable Windows folder containing `OSPOS.exe` that runs OSPOS fully offline with bundled PHP and MariaDB, with nothing installed on the client.

**Architecture:** A Python launcher (PyInstaller `--onedir`) starts a portable MariaDB and PHP's built-in server on `127.0.0.1`, both inside a Windows Job Object, and shows OSPOS in a pywebview (WebView2) window. The launcher also owns first-run setup, backups and printing. A build script downloads pinned runtimes, stages OSPOS, and assembles the folder. `app/` in the repo is not modified; the shipped copy gets one build-time patch (`Paths.php` writable dir).

**Tech Stack:** Python 3.13, pywebview 5.x (WinForms/WebView2 via pythonnet), PyInstaller 6.x, pytest; PHP 8.4 NTS x64 (>= 8.4.28); MariaDB 11.4 LTS winx64 zip; composer (phar), npm.

**Spec:** `docs/superpowers/specs/2026-12-06-portable-desktop-design.md`

## Global Constraints

- Target Windows 10/11 x64 only. No admin rights, no services, no registry writes, no installs on the client.
- Every listening socket binds `127.0.0.1` only.
- All mutable state lives under `<root>/data/`. Updating = replace everything except `data/`.
- Repo `app/`, `public/`, `system` code is not modified. Desktop code lives only in `desktop/`.
- PHP must satisfy composer.json: `>=8.4.28 <8.5`. Extensions: `intl`, `mysqli`, `mbstring`, `gd`, `fileinfo`, `openssl`, `curl`, `zip`, `opcache`.
- DB: database `ospos`, prefix `ospos_`, charset `utf8mb4`, collation `utf8mb4_unicode_520_ci`, driver `MySQLi`.
- Migrations only via `php spark migrate -n App` (never `--all`).
- `.env` keys written every launch: `CI_ENVIRONMENT=production`, `app.allowedHostnames='127.0.0.1'`, `database.default.hostname='127.0.0.1'`, `database.default.port`, `database.default.username='ospos'`, `database.default.password`, `database.default.database='ospos'`, `encryption.key`.
- All user-facing launcher text is Arabic, kept in `desktop/launcher/ospos_launcher/messages.py`.
- All child processes start with `CREATE_NO_WINDOW` and are assigned to the Job Object.
- Python: `snake_case`, type hints on every function, no `TODO`/`FIXME`, no comments restating code (AGENTS.md rules applied to Python).
- Default ports: MariaDB `3307`, PHP `8765`; fall back to any free port.
- Automatic backups: on every clean close, keep the last `7`.

## Review Focus

1. Folder placed under a path with spaces or Arabic letters (e.g. `C:\Users\أحمد\Desktop\OSPOS Portable`) → everything must still start. Test in Task 2 (env/paths) and Task 5 (MariaDB uses short 8.3 paths).
2. Second double-click while running → no second MariaDB on the same datadir; the existing window is brought to front. Test in Task 3.
3. Launcher killed / power loss → next launch starts normally (no orphan processes, no stale lock, InnoDB recovers). Test in Task 3 (job object kills children) and Task 11 smoke test.
4. Port 3307 or 8765 already taken (e.g. XAMPP MySQL on the client) → fallback port used, app works. Test in Task 2.
5. Restore of a wrong/corrupt zip → rejected before current data is touched. Test in Task 9.

---

## File Structure

```
desktop/
├─ requirements.txt              runtime deps (pywebview, pythonnet)
├─ requirements-dev.txt          pytest, pyinstaller
├─ pytest.ini
├─ README-AR.txt                 shipped usage/backup notes (Arabic)
├─ runtime-config/
│  ├─ php.ini
│  └─ my.ini
├─ php/
│  └─ set_admin_password.php     CLI: hashes + stores admin password
├─ build/
│  ├─ versions.json              pinned runtime URLs + sha256
│  ├─ fetch_runtimes.py          download/verify/extract/trim runtimes
│  ├─ stage_ospos.py             composer/npm build + copy + Paths patch
│  └─ build.py                   one-command build → dist/
├─ launcher/
│  ├─ OSPOS.spec                 PyInstaller spec
│  └─ ospos_launcher/
│     ├─ __main__.py             entry: run()
│     ├─ paths.py                AppPaths
│     ├─ state.py                Secrets, DesktopSettings (json in data/)
│     ├─ ports.py                pick_port
│     ├─ envfile.py              render_env, write_env
│     ├─ winapi.py               SingleInstance, JobObject, short_path, message_box, spawn
│     ├─ mariadb.py              MariaDb
│     ├─ php.py                  PhpServer, ensure_uploads_link
│     ├─ firstrun.py             first-run config + setup page api
│     ├─ setup.html              Arabic admin-password page
│     ├─ backup.py               export/restore/auto backup
│     ├─ printing.py             print settings + silent print
│     ├─ app.py                  orchestration, window, menu, shutdown
│     └─ messages.py             Arabic strings
└─ tests/                        pytest, one file per module
```

Shipped folder (built into `dist/OSPOS-Portable/`):

```
OSPOS.exe, _internal/, README-AR.txt
runtime/php/ (php.exe, php.ini, ext/, VC++ DLLs, set_admin_password.php)
runtime/mariadb/ (bin/, share/, my.ini, VC++ DLLs)
ospos/ (app/, public/, vendor/, spark, .env generated at runtime)
data/ (created at first run: mysql/, writable/, uploads/, backups/, logs/, secrets.json, desktop-settings.json)
```

---

### Task 1: Launcher scaffold, paths and persisted state

**Files:**
- Create: `desktop/requirements.txt`, `desktop/requirements-dev.txt`, `desktop/pytest.ini`
- Create: `desktop/launcher/ospos_launcher/__init__.py`, `paths.py`, `state.py`, `messages.py`
- Test: `desktop/tests/test_paths.py`, `desktop/tests/test_state.py`

**Interfaces:**
- Produces:
  - `AppPaths.from_root(root: Path) -> AppPaths` (frozen dataclass) with attributes: `root`, `runtime_php`, `php_exe`, `php_ini`, `runtime_mariadb`, `mariadb_bin`, `my_ini`, `ospos`, `ospos_public`, `env_file`, `data`, `mysql_data`, `writable`, `uploads`, `backups`, `logs`, `secrets_file`, `settings_file`.
  - `AppPaths.ensure_data_dirs() -> None` creates `data/`, `writable/{cache,logs,session,uploads,debugbar}`, `uploads/item_pics`, `backups`, `logs`.
  - `AppPaths.is_writable() -> bool`
  - `resolve_root() -> Path`: folder of `sys.executable` when frozen, else `DESKTOP_DEV_ROOT` env var.
  - `Secrets(db_password: str, encryption_key: str)`; `Secrets.load_or_create(path: Path) -> Secrets`. Password: `secrets.token_urlsafe(24)`; key: `"hex2bin:" + secrets.token_hex(32)`.
  - `DesktopSettings(print_mode: Literal["dialog","direct"]="dialog", printer_name: str|None=None, window: dict|None=None)`; `DesktopSettings.load(path) -> DesktopSettings` (missing/corrupt file → defaults); `.save(path) -> None` (atomic write: tmp + `os.replace`).

- [ ] **Step 1: Write deps files.** `requirements.txt`: `pywebview>=5.3,<6`, `pythonnet>=3.0.5`. `requirements-dev.txt`: `-r requirements.txt`, `pytest>=8`, `pyinstaller>=6.10`. `pytest.ini`: `testpaths = tests`, `pythonpath = launcher build`.
- [ ] **Step 2: Write failing tests**

```python
def test_from_root_places_mutable_state_under_data(tmp_path):
    p = AppPaths.from_root(tmp_path)
    for attr in ("mysql_data", "writable", "uploads", "backups", "logs", "secrets_file", "settings_file"):
        assert getattr(p, attr).is_relative_to(tmp_path / "data")
    assert p.env_file == tmp_path / "ospos" / ".env"
    assert p.php_exe == tmp_path / "runtime" / "php" / "php.exe"

def test_ensure_data_dirs_works_with_arabic_and_spaces(tmp_path):
    root = tmp_path / "سطح المكتب" / "OSPOS Portable"
    p = AppPaths.from_root(root); p.ensure_data_dirs()
    assert (root / "data" / "writable" / "session").is_dir()
    assert (root / "data" / "uploads" / "item_pics").is_dir()

def test_secrets_created_once_then_reused(tmp_path):
    f = tmp_path / "secrets.json"
    a = Secrets.load_or_create(f); b = Secrets.load_or_create(f)
    assert a == b and len(a.db_password) >= 24 and a.encryption_key.startswith("hex2bin:")

def test_settings_corrupt_file_returns_defaults(tmp_path):
    f = tmp_path / "s.json"; f.write_text("{not json", encoding="utf-8")
    assert DesktopSettings.load(f) == DesktopSettings()

def test_settings_roundtrip(tmp_path):
    f = tmp_path / "s.json"
    DesktopSettings(print_mode="direct", printer_name="XP-80").save(f)
    assert DesktopSettings.load(f).printer_name == "XP-80"
```

- [ ] **Step 3: Run** `cd desktop && python -m pytest tests/test_paths.py tests/test_state.py -v` → FAIL (import errors).
- [ ] **Step 4: Implement** `paths.py`, `state.py` per Interfaces. `messages.py` starts with a module of Arabic string constants; add constants as later tasks need them (e.g. `NOT_WRITABLE = "لا يمكن تشغيل البرنامج من هذا المكان. انقل الفولدر إلى D:\\ أو سطح المكتب."`).
- [ ] **Step 5: Run** same command → PASS.
- [ ] **Step 6: Commit** `git add desktop && git commit -m "desktop: launcher scaffold, paths and persisted state"`

---

### Task 2: Ports and `.env` rendering

**Files:**
- Create: `desktop/launcher/ospos_launcher/ports.py`, `envfile.py`
- Test: `desktop/tests/test_ports.py`, `desktop/tests/test_envfile.py`

**Interfaces:**
- Consumes: `Secrets`, `AppPaths`.
- Produces:
  - `pick_port(preferred: int) -> int`: try bind `127.0.0.1:preferred`, else bind port `0` and return OS-chosen port.
  - `render_env(db_port: int, secrets: Secrets) -> str`
  - `write_env(path: Path, content: str) -> None` (UTF-8, no BOM, atomic).

- [ ] **Step 1: Write failing tests**

```python
def test_pick_port_returns_preferred_when_free():
    assert pick_port(free_port_found_by_test) == free_port_found_by_test

def test_pick_port_falls_back_when_taken():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); s.listen(); taken = s.getsockname()[1]
        p = pick_port(taken)
        assert p != taken and p > 0

def test_render_env_contains_required_keys():
    env = render_env(3307, Secrets("pw'x", "hex2bin:ab"))
    assert "CI_ENVIRONMENT=production" in env
    assert "app.allowedHostnames='127.0.0.1'" in env
    assert "database.default.hostname='127.0.0.1'" in env
    assert "database.default.port=3307" in env
    assert "database.default.username='ospos'" in env
    assert "database.default.database='ospos'" in env
    assert "encryption.key=hex2bin:ab" in env

def test_render_env_never_emits_unescaped_quote_in_password():
    assert "database.default.password='pw\\'x'" in render_env(3307, Secrets("pw'x", "k"))
```

(`Secrets.load_or_create` generates `token_urlsafe` so real passwords never contain quotes; the escaping test guards future changes. Check how CI4's DotEnv parses single-quoted values in `vendor/codeigniter4/framework/system/Config/DotEnv.php` and make the expected string match it — if `\'` is not supported, restrict passwords to `[A-Za-z0-9_-]` instead and change this test to assert `ValueError` for a quote.)

- [ ] **Step 2: Run** `python -m pytest tests/test_ports.py tests/test_envfile.py -v` → FAIL.
- [ ] **Step 3: Implement** per Interfaces.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `git commit -m "desktop: port picking and .env rendering"`

---

### Task 3: Windows primitives — single instance, job object, short paths, spawn

**Files:**
- Create: `desktop/launcher/ospos_launcher/winapi.py`
- Test: `desktop/tests/test_winapi.py`

**Interfaces:**
- Produces (all via `ctypes`, no pywin32):
  - `class SingleInstance(name: str)`: context manager; `.acquired: bool`. Name = `"Local\\OSPOS-Portable-" + sha1(str(root).lower()).hexdigest()[:16]`, built by `instance_name(root: Path) -> str`.
  - `bring_existing_window_to_front(title: str) -> bool` (`FindWindowW` + `SetForegroundWindow`; window title is `"OSPOS"`).
  - `class JobObject`: `assign(proc: subprocess.Popen) -> None`; created with `JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`; the handle lives for the launcher's lifetime.
  - `spawn(args: list[str], cwd: Path, log_file: Path, job: JobObject, env: dict|None=None) -> subprocess.Popen` — `CREATE_NO_WINDOW`, stdout+stderr appended to `log_file`.
  - `short_path(p: Path) -> str` — `GetShortPathNameW`; returns `str(p)` if 8.3 names are disabled.
  - `message_box(text: str, title: str = "OSPOS") -> None` — `MessageBoxW` with `MB_RTLREADING | MB_RIGHT`.

- [ ] **Step 1: Write failing tests**

```python
def test_second_single_instance_is_not_acquired(tmp_path):
    n = instance_name(tmp_path)
    with SingleInstance(n) as a, SingleInstance(n) as b:
        assert a.acquired and not b.acquired

def test_instance_name_is_case_insensitive_per_root(tmp_path):
    assert instance_name(Path("C:/X/OSPOS")) == instance_name(Path("c:/x/ospos"))

def test_job_object_kills_child_when_closed(tmp_path):
    # run a helper python that creates a JobObject, spawns `python -c "import time; time.sleep(60)"`,
    # prints the child pid, then exits without cleanup; assert the child pid is gone within 5 s.

def test_short_path_of_arabic_dir_is_ascii_or_original(tmp_path):
    d = tmp_path / "سطح المكتب"; d.mkdir()
    s = short_path(d)
    assert Path(s).exists()
```

- [ ] **Step 2: Run** `python -m pytest tests/test_winapi.py -v` → FAIL.
- [ ] **Step 3: Implement** `winapi.py` per Interfaces.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `git commit -m "desktop: windows primitives (mutex, job object, spawn)"`

---

### Task 4: Runtime fetching and runtime config

**Files:**
- Create: `desktop/build/versions.json`, `desktop/build/fetch_runtimes.py`
- Create: `desktop/runtime-config/php.ini`, `desktop/runtime-config/my.ini`
- Test: `desktop/tests/test_fetch_runtimes.py`

**Interfaces:**
- Produces:
  - `versions.json`: `{"php": {"version", "url", "sha256"}, "mariadb": {"version", "url", "sha256"}, "composer": {"version", "url", "sha256"}}`. Fill with: latest PHP 8.4.x NTS x64 zip (`>=8.4.28`) from `https://windows.php.net/downloads/releases/`; latest MariaDB 11.4.x `winx64` zip from `https://archive.mariadb.org/`; latest composer 2.x phar from `https://getcomposer.org/download/`. sha256 values from the vendors' published checksums.
  - `download_verified(url: str, sha256: str, cache_dir: Path) -> Path` — reuses cached file if hash matches; raises `ChecksumError` on mismatch and deletes the bad file.
  - `fetch_runtimes(cache_dir: Path, out_runtime: Path) -> None` — extracts PHP to `out_runtime/php`, MariaDB to `out_runtime/mariadb` (flatten the top-level folder), removes MariaDB `include/`, `lib/` (keep `lib/plugin/`), `mysql-test/`, `sql-bench/`, `*.pdb`; copies `vcruntime140.dll`, `vcruntime140_1.dll`, `msvcp140.dll` from `C:\Windows\System32` into `php/` and `mariadb/bin/`; copies `runtime-config/php.ini` → `php/php.ini`, `runtime-config/my.ini` → `mariadb/my.ini`, `desktop/php/set_admin_password.php` → `php/`.
- `php.ini`: based on `php.ini-production`; `extension_dir="ext"`; enable the extensions in Global Constraints; `memory_limit=512M`; `upload_max_filesize=16M`; `post_max_size=20M`; `opcache.enable=1`; `opcache.enable_cli=0`; `display_errors=Off`; `log_errors=On`.
- `my.ini` `[mysqld]`: `bind-address=127.0.0.1`, `character-set-server=utf8mb4`, `collation-server=utf8mb4_unicode_520_ci`, `innodb_buffer_pool_size=128M`, `max_allowed_packet=64M`, `skip-name-resolve`. Port and datadir are passed on the command line, not here.

- [ ] **Step 1: Write failing tests**

```python
def test_download_verified_rejects_bad_checksum(tmp_path, http_server_serving_bytes):
    with pytest.raises(ChecksumError):
        download_verified(http_server_serving_bytes.url, "0" * 64, tmp_path)
    assert not any(tmp_path.iterdir())

def test_download_verified_uses_cache(tmp_path, http_server_serving_bytes):
    a = download_verified(url, good_sha, tmp_path); http_server_serving_bytes.stop()
    assert download_verified(url, good_sha, tmp_path) == a
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** `fetch_runtimes.py` (stdlib `urllib`, `hashlib`, `zipfile` only) and the two ini files.
- [ ] **Step 4: Run tests** → PASS. Then run `python desktop/build/fetch_runtimes.py --cache desktop/.cache --out desktop/.cache/runtime` and verify:
  - `desktop/.cache/runtime/php/php.exe -c desktop/.cache/runtime/php/php.ini -m` lists `intl mysqli mbstring gd fileinfo openssl curl zip` and `Zend OPcache`.
  - `desktop/.cache/runtime/mariadb/bin/mariadbd.exe --version` prints `11.4`.
- [ ] **Step 5:** Add `desktop/.cache/` and `dist/` to `.gitignore`. **Commit** `git commit -m "desktop: pinned runtime fetching and runtime config"`

---

### Task 5: MariaDB controller

**Files:**
- Create: `desktop/launcher/ospos_launcher/mariadb.py`
- Test: `desktop/tests/test_mariadb.py` (integration; skipped unless `desktop/.cache/runtime/mariadb` exists)

**Interfaces:**
- Consumes: `AppPaths`, `JobObject`, `spawn`, `short_path`, `Secrets`.
- Produces `class MariaDb(paths: AppPaths, job: JobObject)`:
  - `is_initialized() -> bool` (`data/mysql/mysql/` exists)
  - `initialize() -> None` — `mariadb-install-db.exe --datadir=<short_path> --default-user` … root with no password on first run, local only.
  - `start(port: int) -> None` — `mariadbd.exe --defaults-file=<short my.ini> --datadir=<short datadir> --port=<port> --console`; log `data/logs/mariadb.log`.
  - `wait_ready(timeout: float = 30) -> None` — poll `mariadb-admin ping`; raise `StartupError(log_path)` on timeout or process exit.
  - `bootstrap(secrets: Secrets) -> None` — idempotent: `CREATE DATABASE IF NOT EXISTS ospos CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_520_ci`; `CREATE USER IF NOT EXISTS 'ospos'@'127.0.0.1' IDENTIFIED BY …`; `ALTER USER` same password; `GRANT ALL ON ospos.* TO 'ospos'@'127.0.0.1'`; set root password to `secrets.db_password` too.
  - `query(sql: str, database: str = "ospos") -> str` — runs `mariadb.exe` as `ospos`; password passed via `MYSQL_PWD` env, never argv.
  - `dump(out_file: Path) -> None` — `mariadb-dump --single-transaction --routines --triggers ospos`.
  - `load(sql_file: Path) -> None` — drop + recreate `ospos`, import via stdin.
  - `upgrade_if_needed() -> None` — runs `mariadb-upgrade` when `data/mysql/mariadb_upgrade_info` version differs from `mariadbd --version`.
  - `shutdown(timeout: float = 30) -> None` — `mariadb-admin shutdown`; kill if still alive after timeout.

- [ ] **Step 1: Write failing integration tests**

```python
def test_full_lifecycle_in_arabic_path(tmp_path, runtime_root):
    root = tmp_path / "سطح المكتب" / "OSPOS Portable"
    paths = make_app_paths(root, runtime_root); paths.ensure_data_dirs()
    db = MariaDb(paths, JobObject())
    db.initialize(); port = pick_port(3307); db.start(port); db.wait_ready()
    db.bootstrap(Secrets("pw_1", "k"))
    db.bootstrap(Secrets("pw_1", "k"))   # idempotent
    assert db.query("SELECT @@collation_database").strip().endswith("utf8mb4_unicode_520_ci")
    db.shutdown()
    db.start(port); db.wait_ready(); db.shutdown()   # restart on existing datadir

def test_wait_ready_raises_with_log_path_when_port_taken(...):
    ...  # start on a port bound by a test socket → StartupError whose .log_path is data/logs/mariadb.log
```

- [ ] **Step 2: Run** `python -m pytest tests/test_mariadb.py -v` → FAIL.
- [ ] **Step 3: Implement** `mariadb.py`.
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `git commit -m "desktop: portable MariaDB controller"`

---

### Task 6: OSPOS staging and PHP server controller

**Files:**
- Create: `desktop/build/stage_ospos.py`
- Create: `desktop/launcher/ospos_launcher/php.py`
- Test: `desktop/tests/test_stage_ospos.py`, `desktop/tests/test_php.py`

**Interfaces:**
- Produces:
  - `stage_ospos(repo: Path, out: Path, php_exe: Path, composer_phar: Path) -> None`: `git archive HEAD` of repo into a temp dir (working tree untouched); run `php composer.phar install --no-dev --optimize-autoloader --no-interaction`, `npm ci`, `npm run build`; copy `app/`, `public/`, `vendor/`, `spark`, `preload.php`, `LICENSE` into `out/` (no `tests/ docs/ docker* .github/ node_modules/ writable/`); then `patch_paths(out / "app/Config/Paths.php")`.
  - `patch_paths(paths_php: Path) -> None`: replace exactly `public string $writableDirectory = __DIR__ . '/../../writable';` with `public string $writableDirectory = __DIR__ . '/../../../data/writable';`; raise `PatchError` if the original line is not found exactly once.
  - `ensure_uploads_link(public_dir: Path, data_uploads: Path) -> bool`: if `public/uploads` is a real dir, move its contents into `data/uploads` (no overwrite) and remove it; create NTFS junction (`mklink /J` via `cmd /c`, no admin) `public/uploads → data/uploads`. Return `False` (and keep a real dir) if junctions are unsupported (FAT32/exFAT); the launcher logs that.
  - `class PhpServer(paths: AppPaths, job: JobObject)`:
    - `migrate() -> None` — `php -c php.ini spark migrate -n App` with cwd `ospos/`; raise `MigrationError(output)` on non-zero exit.
    - `start(port: int) -> None` — `php -c php.ini -S 127.0.0.1:<port> -t public vendor/codeigniter4/framework/system/rewrite.php`, cwd `ospos/public` (Items uses relative `./uploads`); log `data/logs/php.log`.
    - `wait_ready(timeout: float = 20) -> None` — GET `http://127.0.0.1:<port>/` until status < 500.
    - `run_script(script: Path, env: dict[str, str]) -> subprocess.CompletedProcess`.
    - `stop() -> None`.

- [ ] **Step 1: Write failing tests**

```python
def test_patch_paths_relocates_writable(tmp_path):
    f = tmp_path / "Paths.php"; f.write_text(REAL_LINE_CONTEXT, encoding="utf-8")
    patch_paths(f)
    assert "__DIR__ . '/../../../data/writable'" in f.read_text(encoding="utf-8")

def test_patch_paths_fails_loudly_when_line_changed(tmp_path):
    f = tmp_path / "Paths.php"; f.write_text("<?php // nothing", encoding="utf-8")
    with pytest.raises(PatchError): patch_paths(f)

def test_ensure_uploads_link_moves_existing_files_and_links(tmp_path):
    pub = tmp_path / "public"; (pub / "uploads" / "item_pics").mkdir(parents=True)
    (pub / "uploads" / "logo.png").write_bytes(b"x")
    data = tmp_path / "data" / "uploads"
    assert ensure_uploads_link(pub, data)
    assert (data / "logo.png").exists() and (pub / "uploads" / "logo.png").exists()
    assert ensure_uploads_link(pub, data)   # idempotent on second launch
```

Integration test in `test_php.py` (skipped unless runtime + staged OSPOS exist in `desktop/.cache/`): start MariaDB (Task 5), bootstrap, `write_env`, `migrate()`, `start()`, `wait_ready()`, GET `/` → response body contains `login`; `migrate()` again is a no-op success.

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement** `stage_ospos.py`, `php.py`.
- [ ] **Step 4:** Run `python desktop/build/stage_ospos.py --repo . --out desktop/.cache/ospos`, then `python -m pytest tests/test_stage_ospos.py tests/test_php.py -v` → PASS.
- [ ] **Step 5: Commit** `git commit -m "desktop: stage OSPOS and run it on PHP built-in server"`

---

### Task 7: First run — Arabic defaults and admin password page

**Files:**
- Create: `desktop/php/set_admin_password.php`
- Create: `desktop/launcher/ospos_launcher/firstrun.py`, `setup.html`
- Test: `desktop/tests/test_firstrun.py`

**Interfaces:**
- Consumes: `MariaDb.query`, `PhpServer.run_script`, `Secrets`.
- Produces:
  - `set_admin_password.php`: reads env `OSPOS_DB_HOST`, `OSPOS_DB_PORT`, `OSPOS_DB_USER`, `OSPOS_DB_PASS`, `OSPOS_NEW_PASSWORD`; `password_hash(..., PASSWORD_DEFAULT)`; `UPDATE ospos_employees SET password=?, hash_version=2 WHERE username='admin'` via mysqli prepared statement; exits `0` only if exactly 1 row matched. (Hash format matches `app/Models/Employee.php` `hash_version === '2'` → `password_verify`.)
  - `is_first_run_pending(paths: AppPaths) -> bool` — true until `data/first-run.done` exists.
  - `apply_defaults(db: MariaDb) -> None` — `UPDATE ospos_app_config SET value='ar-EG' WHERE key='language_code'`; `… value='arabic' WHERE key='language'`.
  - `class SetupApi` (pywebview `js_api`): `set_admin_password(password: str, confirm: str) -> dict` → `{"ok": bool, "error": str|None}`. Rules: equal, length ≥ 8, not `pointofsale`. On success writes `data/first-run.done` and returns ok; the page then navigates to the OSPOS URL passed in as `window.OSPOS_URL`.
  - `setup.html`: RTL Arabic page, title "إعداد البرنامج لأول مرة", two password fields, one button "حفظ ومتابعة", inline error text.

- [ ] **Step 1: Write failing tests**

```python
@pytest.mark.parametrize("pw,confirm,ok", [
    ("abc12345", "abc12345", True),
    ("abc12345", "abc12346", False),
    ("short", "short", False),
    ("pointofsale", "pointofsale", False),
])
def test_set_admin_password_validation(pw, confirm, ok, fake_php):
    assert SetupApi(fake_php, paths, url).set_admin_password(pw, confirm)["ok"] is ok

def test_first_run_marker_written_only_on_success(...): ...
```

Integration (skip-guarded): after migrate + `apply_defaults` + `set_admin_password("abc12345","abc12345")`, POST OSPOS login with `admin`/`abc12345` succeeds (302 to `home`) and with `admin`/`pointofsale` fails.

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `git commit -m "desktop: first-run Arabic defaults and admin password setup"`

---

### Task 8: Backup export, restore and automatic backups

**Files:**
- Create: `desktop/launcher/ospos_launcher/backup.py`
- Test: `desktop/tests/test_backup.py`

**Interfaces:**
- Consumes: `MariaDb.dump/load`, `PhpServer.migrate`, `AppPaths`.
- Produces:
  - Backup zip format: `manifest.json` (`{"format": "ospos-portable-backup", "version": 1, "created": iso8601, "app_version": str}`), `ospos.sql`, `uploads/…`.
  - `export_backup(db, paths, out_zip: Path) -> None`.
  - `validate_backup(zip_path: Path) -> None` — raises `InvalidBackup` unless the zip opens, manifest `format`/`version` match, and `ospos.sql` exists and contains `CREATE TABLE \`ospos_app_config\``.
  - `restore_backup(db, php, paths, zip_path: Path) -> None` — `validate_backup` first; then `auto_backup(reason="pre-restore")`; `db.load(sql)`; replace `data/uploads` contents; `php.migrate()`.
  - `auto_backup(db, paths, reason: str, keep: int = 7) -> Path` — writes `data/backups/OSPOS-<reason>-<YYYYmmdd-HHMMSS>.zip`, then deletes oldest beyond `keep` among files of the same reason.
  - Dialogs (wired in Task 9): export uses `window.create_file_dialog(webview.SAVE_DIALOG, save_filename=f"OSPOS-backup-{date}.zip")`; restore uses `OPEN_DIALOG` + `window.create_confirmation_dialog("استرجاع", messages.RESTORE_WARNING)`; after restore `window.load_url(url)`.

- [ ] **Step 1: Write failing tests**

```python
def test_validate_rejects_random_zip(tmp_path): ...            # raises InvalidBackup
def test_validate_rejects_non_zip(tmp_path): ...               # raises InvalidBackup
def test_restore_invalid_backup_touches_nothing(fakes): assert fakes.calls == []
def test_auto_backup_keeps_last_7_per_reason(tmp_path, fake_db):
    for _ in range(9): auto_backup(fake_db, paths, "close")
    auto_backup(fake_db, paths, "pre-restore")
    assert len(list(paths.backups.glob("OSPOS-close-*.zip"))) == 7
    assert len(list(paths.backups.glob("OSPOS-pre-restore-*.zip"))) == 1
```

Integration (skip-guarded): make a sale row via SQL → export → delete row → restore → row is back; uploaded file round-trips.

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS.
- [ ] **Step 5: Commit** `git commit -m "desktop: backup export, restore and automatic backups"`

---

### Task 9: App orchestration, window and shutdown

**Files:**
- Create: `desktop/launcher/ospos_launcher/app.py`, `__main__.py`
- Menu: "نسخة احتياطية" submenu ("حفظ نسخة احتياطية…", "استرجاع نسخة احتياطية…") wired to Task 8 functions with the dialogs described there
- Test: `desktop/tests/test_app.py`

**Interfaces:**
- Consumes: everything from Tasks 1–8, incl. `auto_backup` (Task 8).
- Produces:
  - `startup(paths: AppPaths, job: JobObject) -> Running` where `Running(db: MariaDb, php: PhpServer, url: str, first_run: bool)`. Order (spec §Launcher): writable check → `ensure_data_dirs` → secrets → init MariaDB if needed → pick ports (3307/8765) → start+wait MariaDB → bootstrap → `upgrade_if_needed` → if schema/MariaDB version changed and DB not empty: `auto_backup(reason="pre-upgrade")` (Task 8) → `write_env` → `ensure_uploads_link` → `migrate` → `apply_defaults` if first run → start+wait PHP.
  - `shutdown(running: Running, settings: DesktopSettings) -> None`: stop PHP → `auto_backup(reason="close")` → `db.shutdown()`.
  - `run() -> int` (entry): `SingleInstance`; if not acquired → `bring_existing_window_to_front("OSPOS")` and return 0. Startup errors → `message_box(messages.STARTUP_FAILED.format(log=...))`, shutdown what started, return 1. Window: `webview.create_window("OSPOS", url_or_setup_page, js_api=..., maximized=True)`, `webview.start(gui="edgechromium", menu=build_menu(...))`; closing event → `shutdown`. The backup submenu (Task 8 functions) is built here; Task 10 adds printing through `build_menu(window, running, settings) -> list[Menu]`.
  - WebView2 missing (pywebview raises on `edgechromium`): `message_box(messages.WEBVIEW2_MISSING)`, `webbrowser.open(url)`, then a minimal `tkinter` window "OSPOS يعمل — أغلق هذه النافذة لإيقافه"; closing it → `shutdown`.

- [ ] **Step 1: Write failing tests** with fake `MariaDb`/`PhpServer` recording calls:

```python
def test_startup_order_first_run(fakes): assert fakes.calls == ["db.initialize","db.start","db.wait_ready","db.bootstrap","db.upgrade_if_needed","write_env","uploads_link","php.migrate","apply_defaults","php.start","php.wait_ready"]
def test_startup_skips_initialize_and_defaults_on_later_runs(fakes): ...
def test_startup_failure_stops_started_db(fakes_php_migrate_fails): assert "db.shutdown" in calls
def test_shutdown_order(fakes): assert calls == ["php.stop","auto_backup","db.shutdown"]
def test_run_returns_0_and_focuses_when_already_running(monkeypatch): ...
def test_run_refuses_unwritable_root(monkeypatch): # message_box called with messages.NOT_WRITABLE, returns 1
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS. Manual: `set DESKTOP_DEV_ROOT=<assembled test root>` then `python -m ospos_launcher` → setup page, then OSPOS login in Arabic; close window → no `php.exe`/`mariadbd.exe` in Task Manager.
- [ ] **Step 5: Commit** `git commit -m "desktop: launcher orchestration, window and clean shutdown"`

---

### Task 10: Printing — dialog and direct modes

**Files:**
- Create: `desktop/launcher/ospos_launcher/printing.py`
- Modify: `desktop/launcher/ospos_launcher/app.py` (menu "إعدادات الطباعة"; inject script on every page load)
- Test: `desktop/tests/test_printing.py`

**Interfaces:**
- Consumes: `DesktopSettings`, pywebview window.
- Produces:
  - `list_printers() -> list[str]` — `System.Drawing.Printing.PrinterSettings.InstalledPrinters` via pythonnet.
  - `PRINT_OVERRIDE_JS: str` — `window.print = () => window.pywebview.api.print_page();` injected on `window.events.loaded` only when `settings.print_mode == "direct"`.
  - `class PrintApi` (`js_api`, merged with `SetupApi` into one api object in `app.py`): `print_page() -> dict` → `{"ok": bool, "fallback": bool}`. If the configured printer is not in `list_printers()`: show `messages.PRINTER_MISSING`, switch `print_mode` to `"dialog"`, save settings, call original print via `window.evaluate_js("window.__osposPrint()")` (inject script saves `window.__osposPrint = window.print.bind(window)` before overriding). Otherwise on the UI thread: `core = window.native.browser.webview.CoreWebView2`; `ps = core.Environment.CreatePrintSettings()`; `ps.PrinterName = name`; `ps.ShouldPrintBackgrounds = True`; `ps.ShouldPrintHeaderAndFooter = False`; `core.PrintAsync(ps)`. (Verify the exact attribute path to the `CoreWebView2` object against the installed pywebview version's `platforms/winforms.py`/`edgechromium.py` before writing code.)
  - Menu "إعدادات الطباعة": a small RTL HTML dialog window (`webview.create_window`, 360×260) listing "نافذة الطباعة" / "طباعة مباشرة على:" + `<select>` of printers; saves via `PrintApi.save_settings(mode: str, printer: str|None) -> dict`; reloads main window so the override is (un)installed.

- [ ] **Step 1: Write failing tests**

```python
def test_missing_printer_falls_back_to_dialog(monkeypatch, tmp_path):
    monkeypatch.setattr(printing, "list_printers", lambda: ["Microsoft Print to PDF"])
    api = PrintApi(settings=DesktopSettings(print_mode="direct", printer_name="XP-80"), ...)
    assert api.print_page() == {"ok": True, "fallback": True}
    assert DesktopSettings.load(settings_file).print_mode == "dialog"

def test_save_settings_rejects_unknown_printer(monkeypatch): ...  # {"ok": False}
def test_override_js_only_injected_in_direct_mode(...): ...
```

- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** → PASS. Manual: set direct mode to "Microsoft Print to PDF", complete a sale in OSPOS, receipt page print → PDF save prompt from the *driver* only (no WebView2 print dialog). With a thermal printer if available: prints with no dialog.
- [ ] **Step 5: Commit** `git commit -m "desktop: dialog and direct receipt printing"`

---

### Task 11: Packaging, one-command build and smoke test

**Files:**
- Create: `desktop/launcher/OSPOS.spec`, `desktop/build/build.py`, `desktop/README-AR.txt`
- Create: `desktop/SMOKE-TEST.md`
- Test: `desktop/tests/test_build.py`

**Interfaces:**
- Consumes: `fetch_runtimes`, `stage_ospos`.
- Produces:
  - `OSPOS.spec`: onedir, `console=False`, name `OSPOS`, icon from `branding/` (convert to `.ico` if only PNG/SVG exist; commit the `.ico` under `desktop/launcher/`), datas: `setup.html`; hiddenimports for `webview.platforms.edgechromium`, `clr`.
  - `build.py [--version X]`: `fetch_runtimes` → `stage_ospos` → `pyinstaller desktop/launcher/OSPOS.spec` → assemble `dist/OSPOS-Portable/` (exe + `_internal/` + `runtime/` + `ospos/` + `README-AR.txt`; **no** `data/`) → `dist/OSPOS-Portable-<version>.zip`. Version default = `git describe --tags --always`.
  - `assert_layout(dist_dir: Path) -> None` raises if any required path is missing or `data/` / `.env` is present.
  - `README-AR.txt`: how to run, don't put in Program Files, "Run anyway" on SmartScreen first time, how to back up/restore/move to another PC, how to update (replace everything except `data`).

- [ ] **Step 1: Write failing test** `test_assert_layout_rejects_shipped_data_or_env(tmp_path)` and `test_assert_layout_accepts_complete_tree(tmp_path)`.
- [ ] **Step 2: Run** → FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4:** Run `python -m pytest -v` (whole suite) → PASS. Run `python desktop/build/build.py` → `dist/OSPOS-Portable-<version>.zip` exists, size reported.
- [ ] **Step 5: Smoke test** (write the checklist in `SMOKE-TEST.md`, execute it in Windows Sandbox — no PHP/MySQL/Python/VC++ installed):
  1. Unzip to `C:\Users\WDAGUtilityAccount\Desktop\مجلد تجربة\` → run `OSPOS.exe` → "Run anyway" → setup page appears in Arabic.
  2. Set password → OSPOS login in Arabic → login with new password works, `pointofsale` doesn't.
  3. Add item with picture, make a sale, print receipt in dialog mode and in direct mode (Microsoft Print to PDF).
  4. Double-click `OSPOS.exe` again → same window focused, one `mariadbd.exe`.
  5. Close → no `php.exe`/`mariadbd.exe` left; `data/backups/` has one `close` zip.
  6. Kill `OSPOS.exe` from Task Manager while open → children gone → relaunch works, sale still there.
  7. Export backup → unzip a fresh copy elsewhere → restore backup there → item + picture + sale present.
  8. Start a dummy listener on 3307 and 8765 (`python -m http.server 8765` etc.) → app still starts.
  9. Update simulation: replace everything except `data/` with the same build → data intact.
- [ ] **Step 6: Commit** `git commit -m "desktop: PyInstaller packaging, build script and smoke test"`
