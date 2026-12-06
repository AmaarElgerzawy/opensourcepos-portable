# OSPOS Portable Desktop — Design

Date: 2026-12-06
Status: draft, awaiting approval

## Intent

Ship OSPOS to a shop's cashier PC as a **portable Windows program**: a folder
containing `OSPOS.exe` that runs fully offline, with **nothing installed** on
the client machine — no Apache, no XAMPP, no MySQL service, no Python, no admin
rights. Copy the folder, double-click the exe, sell.

Why: the owner deploys to clients who have no internet and no technical
skills; installing a web stack per client is the pain being removed.

## Goals

- One folder, one exe. Double-click → OSPOS window opens, logged-in flow as usual.
- Works with no internet connection at all.
- No installation, no admin rights, no Windows services, no registry writes.
- All existing OSPOS features keep working (sales, receivings, inventory,
  reports, taxes, gift cards, receipts/printing, all languages incl. Arabic).
- Data lives inside the folder (`data/`); backing up = copying the folder
  while the app is closed.
- Clean shutdown on window close: no orphaned `php.exe` / `mariadbd.exe`.
- Reproducible build from this repo with one command.

## Non-goals

- Rewriting OSPOS in Python. Python is only the launcher.
- Multi-terminal / LAN use (several cashiers sharing one DB).
- Installer (MSI/Setup.exe), auto-update, code signing (may come later).
- macOS / Linux builds.
- Windows 7/8 and 32-bit Windows.

## Anti-goals (failure even if it "works")

- Any step requiring the client to install something or run as admin.
- Data loss or DB corruption on normal close, or on a crash/power loss beyond
  what InnoDB already guarantees.
- A second launch starting a second DB on the same data directory.
- Forking OSPOS PHP code heavily. Changes to `app/` must be minimal and
  upstream-friendly; desktop-specific behaviour lives in the launcher.
- Server reachable from the network (must bind to `127.0.0.1` only).

## Constraints (from the codebase)

- PHP `>=8.2.36 <8.3 || >=8.3.37 <8.4 || >=8.4.28 <8.5 || ...`, needs
  `ext-intl`, `mysqli`, `mbstring`, `gd`, `fileinfo`, `openssl`, `curl`, `zip`
  (builder to confirm the full list from `composer.json` deps and runtime).
- DB must be MySQL 8.0.1+/8.4 or **MariaDB 10.6+**; driver `MySQLi`, prefix
  `ospos_`, charset `utf8mb4`, collation `utf8mb4_unicode_520_ci`.
  SQLite is not an option — queries are MySQL-specific.
- Config comes from `.env`: `app.allowedHostnames` is **required** in
  production (app refuses to start otherwise); `database.default.*`;
  `encryption.key` (falls back to auto-generation).
- Schema is created by 49 migrations in `app/Database/Migrations/`. On an
  empty DB, `Login` detects `isNewInstall` and runs migrations on first login
  POST (`MY_Migration::runLocked()`); `php spark migrate` also works.
- Web root is `public/`; CI4 routes need a front-controller router for PHP's
  built-in server: `vendor/codeigniter4/framework/system/rewrite.php`
  (what `spark serve` uses).
- `writable/` (cache, session, logs, uploads, backup) must be writable.

## Approaches considered

1. **Wrap existing OSPOS (chosen).** Python launcher + bundled portable PHP
   (built-in server, no Apache) + bundled portable MariaDB, shown in a native
   window via WebView2. Days of work, keeps every feature, easy to take
   upstream updates. Cost: ~150–250 MB folder.
2. **Rewrite in Python (PySide6 + SQLite).** Small and pure Python, but a
   months-long rebuild with a reduced feature set; none of OSPOS survives.
   Rejected: the owner's goal is portability, not a Python codebase.
3. (Dropped) Docker / XAMPP-based bundles — both require installation.

The owner picked approach 1.

## Design

### Folder layout (shipped)

```
OSPOS-Portable/
├─ OSPOS.exe              PyInstaller --onedir launcher
├─ _internal/             PyInstaller runtime (Python, pywebview)
├─ runtime/
│  ├─ php/                PHP 8.4 NTS x64 zip + php.ini + VC++ runtime DLLs
│  └─ mariadb/            MariaDB 11.4 LTS x64 zip (bin/, share/) + VC++ DLLs
├─ app/                   OSPOS: app/, public/, vendor/ (no-dev), spark, .env (generated)
│  └─ writable/           OSPOS writable dir
├─ data/
│  ├─ mysql/              MariaDB datadir
│  ├─ secrets.json        generated DB password + encryption key
│  └─ logs/               launcher, php, mariadb logs
└─ README-AR.txt          short Arabic usage/backup notes
```

`--onedir`, not `--onefile`: a single exe would re-extract hundreds of MB to
`%TEMP%` on every start.

### Launcher (Python 3.12, `desktop/launcher/`)

Startup sequence:

1. Resolve root = folder of `OSPOS.exe`. Refuse to run (Arabic + English
   message box) if root is not writable (e.g. under `Program Files`).
2. **Single instance:** named Windows mutex `Local\OSPOS-Portable-<hash(root)>`.
   If already held → bring existing window to front (or show message) and exit.
3. **First run** (no `data/mysql/`): run `mariadb-install-db.exe
   --datadir=data/mysql`, generate random DB password + encryption key into
   `data/secrets.json`.
4. Pick two free ports on `127.0.0.1` (prefer 3307 / 8765, fall back to any).
5. Start `mariadbd.exe --datadir=... --bind-address=127.0.0.1 --port=<p>
   --skip-networking=0 --console` (no service). Wait until it accepts
   connections (timeout ~30 s → error dialog with log path).
6. First run only: create database `ospos` and user `ospos@127.0.0.1` with the
   generated password (via `mariadb.exe` client as root over the socket/pipe).
7. Write `app/.env` every launch: `CI_ENVIRONMENT=production`,
   `app.allowedHostnames='127.0.0.1'`, `database.default.hostname='127.0.0.1'`,
   `port`, `username`, `password`, `encryption.key`.
8. Run `php spark migrate -n App` so the schema is current before the UI
   opens. Not `--all`: only App-namespace migrations may touch the DB
   (see AGENTS.md on `$namespace`).
9. Start `php.exe -S 127.0.0.1:<p> -t app/public
   vendor/codeigniter4/framework/system/rewrite.php` with `-c runtime/php/php.ini`.
   Wait for HTTP 200/302 on `/`.
10. Open a pywebview window (`http://127.0.0.1:<p>/`), title "OSPOS",
    maximized, using the Edge WebView2 backend. Window state persisted
    in `data/`.

Shutdown (window closed, or launcher killed via console ctrl event):

- Terminate PHP server.
- `mariadb-admin.exe shutdown` (clean InnoDB shutdown), wait up to ~30 s,
  then kill as last resort.
- Child processes are put in a Windows **Job Object** with
  `KILL_ON_JOB_CLOSE` so they die if the launcher crashes.
- All child processes start with `CREATE_NO_WINDOW` (no console flashes).

### WebView2 fallback

Target is Windows 10/11 x64 only. If the WebView2 runtime is missing (rare,
stripped Windows 10): show an Arabic message explaining how to get it, then
open the URL in the default browser and keep a small "OSPOS is running —
close to stop" window. Direct printing is unavailable in this fallback.

### Printing (owner: support both modes)

Per-machine setting in `data/desktop-settings.json`, changed from the
launcher's menu ("إعدادات الطباعة"):

- **Dialog mode (default):** OSPOS's existing `window.print()`; WebView2
  shows its print dialog.
- **Direct mode:** the user picks a Windows printer (e.g. the thermal
  receipt printer) once. The launcher injects a script that overrides
  `window.print()` to call a pywebview `js_api` method, which prints the
  current page silently via WebView2 `CoreWebView2.PrintAsync` with
  `ShouldPrintShowDialog`-free settings and the chosen `PrinterName`
  (reached through pywebview's WinForms/pythonnet native handle). No change
  to `app/`. If the chosen printer is missing, fall back to dialog mode and
  tell the user.

Printer drivers are the client's own concern.

### Backup and moving data (owner request)

Launcher menu "نسخة احتياطية":

- **Export:** `mariadb-dump --single-transaction` of `ospos` plus
  `data/writable/uploads/` into one `OSPOS-backup-<date>.zip`, saved where
  the user chooses (e.g. a USB stick).
- **Restore:** pick a backup zip → confirm (Arabic warning that current data
  is replaced) → automatic safety backup of current data to `data/backups/`
  → drop/recreate DB → import → copy uploads → `spark migrate -n App` →
  reload window. This is also how data moves to another PC.
- **Automatic:** on every clean close, a dump to `data/backups/`, keeping
  the last 7.

### First-run defaults (owner approved)

After the first migration the launcher sets OSPOS `app_config` language to
Arabic, and forces the default `admin` / `pointofsale` user to change the
password on first login (mechanism left to the builder; prefer an existing
OSPOS setting over an `app/` change). Currency, timezone and company details
are set by the owner in OSPOS settings.

### PHP runtime

- Official windows.php.net NTS x64 zip, pinned version + SHA-256.
- `php.ini` from `php.ini-production` with required extensions enabled,
  `extension_dir` relative, `upload_max_filesize` etc. sane, `date.timezone`
  left to OSPOS config, OPcache enabled.
- PHP built-in server is single-threaded on Windows. Acceptable for one
  cashier; OSPOS pages don't make concurrent self-requests (builder to verify
  no request blocks on another, e.g. long report + AJAX).

### MariaDB runtime

- Official MariaDB 11.4 LTS winx64 zip, pinned + SHA-256; strip `include/`,
  `lib/` test/debug files, `mysql-test`, `.pdb` to save space.
- `my.ini` in `runtime/mariadb/`: `innodb_buffer_pool_size=128M`,
  `character-set-server=utf8mb4`, `collation-server=utf8mb4_unicode_520_ci`,
  `sql_mode` compatible with OSPOS (match `docker-compose.yml`).

### Build (`desktop/build.ps1` or `desktop/build.py`)

One command on a dev machine with internet:

1. Download & verify PHP, MariaDB, VC++ runtime DLLs (cached in `desktop/.cache/`).
2. `composer install --no-dev --optimize-autoloader` and `npm ci && npm run build`
   into a staging copy of the repo (do not touch the working tree).
3. Copy OSPOS (`app/`, `public/`, `vendor/`, `spark`, `writable/` skeleton)
   into `dist/OSPOS-Portable/app/`, excluding tests, docs, docker, `.git`.
4. `pyinstaller --onedir --noconsole --icon branding/...ico` the launcher.
5. Assemble folder, write `README-AR.txt`, zip to `dist/OSPOS-Portable-<version>.zip`.

### Repo placement

All desktop code in a new top-level `desktop/` folder of this repo
(`launcher/`, `build.*`, `runtime-config/` for `php.ini`/`my.ini`,
`requirements.txt`). No changes to `app/` expected; if one is needed it goes
through normal OSPOS PR rules (AGENTS.md).

### Testing

- Launcher unit tests (pytest): port picking, `.env` rendering, secrets
  generation, first-run detection, single-instance guard.
- Smoke test script: build → launch on a clean Windows VM / Windows Sandbox
  with no PHP/MySQL/VC++ installed → login → make a sale → print preview →
  close → relaunch → sale still there → no leftover processes.

## Decided by the owner

- Approach 1 (wrap, not rewrite).
- Offline, no installation on client, portable exe folder.
- Target: Windows 10/11 x64 only.
- No import from existing OSPOS installs; instead, backup export/restore
  for moving data.
- Printing: both dialog and direct (silent) modes.
- First run: Arabic UI, forced password change.
- Unsigned exe is acceptable ("Run anyway" on first launch).

## My calls (owner may override)

- pywebview + WebView2 for the window; PyInstaller `--onedir`.
- MariaDB 11.4 LTS over MySQL (smaller, simple portable zip, supported by OSPOS).
- PHP 8.4 NTS.
- Code lives in `desktop/` in this repo.
- Migrations run by the launcher via `spark`, not by the first-login web flow.
- Default ports 3307/8765 with automatic fallback.
- No WebView2 bundling, no code signing in v1.

- **Updates (my call):** a new version ships as a whole new folder; the
  client replaces everything except `data/`. So every mutable file lives in
  `data/`: OSPOS `writable/` is relocated to `data/writable/` (via
  `app/Config/Paths.php` / launcher, builder's choice of mechanism), plus
  `secrets.json`, logs and the MariaDB datadir. On each launch, if the
  migration version or MariaDB version changed, the launcher first writes a
  `mariadb-dump` to `data/backups/` and then runs `mariadb-upgrade` and
  `spark migrate -n App`.
- `sql_mode`: left to the builder (`docker-compose.yml` sets none).

## Left to the builder

- Exact PHP extension list and php.ini values.
- Exact MariaDB first-run bootstrap commands (root auth on Windows zip).
- Whether `spark migrate` alone handles a brand-new DB or the CI3→CI4
  `migrateToCI4()` step in `Login` must also run.
- Icon, window size persistence, log rotation.
