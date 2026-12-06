import json
from pathlib import Path
from typing import Any, Protocol

from ospos_launcher import messages
from ospos_launcher.envfile import DB_USER
from ospos_launcher.mariadb import MariaDb
from ospos_launcher.paths import AppPaths
from ospos_launcher.ports import HOST
from ospos_launcher.state import Secrets

DEFAULT_PASSWORD = "pointofsale"
MIN_PASSWORD_LENGTH = 8
SETUP_PAGE = Path(__file__).with_name("setup.html")


class ScriptRunner(Protocol):
    def run_script(self, script: Path, env: dict[str, str]) -> Any: ...


def first_run_marker(paths: AppPaths) -> Path:
    return paths.data / "first-run.done"


def is_first_run_pending(paths: AppPaths) -> bool:
    return not first_run_marker(paths).exists()


def apply_defaults(db: MariaDb) -> None:
    db.query(
        "UPDATE ospos_app_config SET value='ar-EG' WHERE `key`='language_code';"
        "UPDATE ospos_app_config SET value='arabic' WHERE `key`='language';"
    )


def render_setup_page(ospos_url: str) -> str:
    safe_url = json.dumps(ospos_url).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    return SETUP_PAGE.read_text(encoding="utf-8").replace("__OSPOS_URL__", safe_url)


class SetupApi:
    def __init__(self, php: ScriptRunner, paths: AppPaths, db_port: int, secrets: Secrets) -> None:
        self._php = php
        self._paths = paths
        self._db_port = db_port
        self._secrets = secrets

    def set_admin_password(self, password: str, confirm: str) -> dict[str, Any]:
        if not is_first_run_pending(self._paths):
            return {"ok": False, "error": messages.SETUP_ALREADY_DONE}
        if password != confirm:
            return {"ok": False, "error": messages.PASSWORD_MISMATCH}
        if len(password) < MIN_PASSWORD_LENGTH:
            return {"ok": False, "error": messages.PASSWORD_TOO_SHORT}
        if password == DEFAULT_PASSWORD:
            return {"ok": False, "error": messages.PASSWORD_IS_DEFAULT}
        result = self._php.run_script(
            self._paths.runtime_php / "set_admin_password.php",
            {
                "OSPOS_DB_HOST": HOST,
                "OSPOS_DB_PORT": str(self._db_port),
                "OSPOS_DB_USER": DB_USER,
                "OSPOS_DB_PASS": self._secrets.db_password,
                "OSPOS_NEW_PASSWORD": password,
            },
        )
        if result.returncode != 0:
            return {"ok": False, "error": messages.PASSWORD_SAVE_FAILED}
        first_run_marker(self._paths).write_text("done", encoding="utf-8")
        return {"ok": True, "error": None}
