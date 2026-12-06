# Portable OSPOS smoke test

Run on a clean Windows 10/11 x64 machine with no PHP, MySQL/MariaDB, Python or
Visual C++ runtime installed. Windows Sandbox is a good fit.

Build first: `desktop/.venv/Scripts/python desktop/build/build.py`
→ `dist/OSPOS-Portable-<version>.zip`.

| # | Step | Expected |
|---|------|----------|
| 1 | Unzip to `Desktop\مجلد تجربة\`, run `OSPOS.exe`, click "Run anyway" on SmartScreen | Window "OSPOS" opens with the Arabic first-run page |
| 2 | Set an admin password (8+ chars), save | OSPOS login in Arabic; login with the new password works, `pointofsale` is rejected |
| 3 | Add an item with a picture, make a sale | Sale completes, picture shows |
| 4 | Print the receipt in dialog mode | WebView2 print dialog appears |
| 5 | "إعدادات الطباعة" → direct mode on "Microsoft Print to PDF" (or a thermal printer), print a receipt | No WebView2 print dialog; the printer receives the job |
| 6 | Double-click `OSPOS.exe` again | Existing window comes to front; only one `mariadbd.exe` in Task Manager |
| 7 | Close the window | No `php.exe` / `mariadbd.exe` left; `data\backups` has a new `OSPOS-close-*.zip` |
| 8 | Start the app, kill `OSPOS.exe` in Task Manager | `php.exe` and `mariadbd.exe` disappear; relaunch works and the sale is still there |
| 9 | "نسخة احتياطية" → export to a file; unzip a fresh bundle elsewhere, restore that file | Item, picture and sale are present in the fresh copy |
| 10 | Restore a random `.zip` | Arabic "not a valid backup" message, data unchanged |
| 11 | Occupy ports 3307 and 8765 (`python -m http.server 8765`, any listener on 3307), start the app | App still starts |
| 12 | Replace everything except `data\` with the same bundle, start | Data intact |

Verified on the build machine on 2026-12-06: steps 1 (Arabic path, setup page),
6, 7, 8 and the backup validity of step 7. Steps 2–5 and 9–12 are covered by
automated tests against the real runtimes (`desktop/tests`), except printing to
real paper and running without the Visual C++ runtime installed.
