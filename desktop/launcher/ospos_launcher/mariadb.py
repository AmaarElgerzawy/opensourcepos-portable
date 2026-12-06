import os
import re
import subprocess
import time
from pathlib import Path

from ospos_launcher.envfile import DB_NAME, DB_USER
from ospos_launcher.paths import AppPaths
from ospos_launcher.ports import HOST
from ospos_launcher.state import Secrets
from ospos_launcher.winapi import JobObject, spawn

LOCAL_ROOT_HOSTS = ("localhost", "127.0.0.1", "::1")


class StartupError(Exception):
    def __init__(self, message: str, log_path: Path) -> None:
        super().__init__(message)
        self.log_path = log_path


class DbCommandError(Exception):
    pass


def root_password(secrets: Secrets) -> str:
    return secrets.root_password or secrets.db_password


def sql_string(value: str) -> str:
    return "'" + value.replace("\\", "\\\\").replace("'", "\\'") + "'"


class MariaDb:
    def __init__(self, paths: AppPaths, job: JobObject) -> None:
        self.paths = paths
        self.job = job
        self.port: int | None = None
        self.log_path = paths.logs / "mariadb.log"
        self._proc: subprocess.Popen | None = None
        self._passwords: dict[str, str] = {}

    def _exe(self, name: str) -> str:
        return str(self.paths.mariadb_bin / name)

    def _client_args(self, user: str) -> list[str]:
        return [f"--host={HOST}", f"--port={self.port}", "--protocol=TCP", f"--user={user}"]

    def _run(self, args: list[str], user: str, stdin: bytes | None = None, stdout_file: Path | None = None) -> str:
        env = dict(os.environ, MYSQL_PWD=self._passwords.get(user, ""))
        out = open(stdout_file, "wb") if stdout_file else subprocess.PIPE
        try:
            result = subprocess.run(
                args, input=stdin, stdout=out, stderr=subprocess.PIPE, env=env,
                cwd=self.paths.mariadb_bin, creationflags=subprocess.CREATE_NO_WINDOW,
            )
        finally:
            if stdout_file:
                out.close()
        if result.returncode != 0:
            raise DbCommandError(result.stderr.decode("utf-8", errors="replace").strip())
        return "" if stdout_file else result.stdout.decode("utf-8", errors="replace")

    def is_initialized(self) -> bool:
        return (self.paths.mysql_data / "mysql").is_dir()

    def initialize(self) -> None:
        self.paths.mysql_data.mkdir(parents=True, exist_ok=True)
        result = subprocess.run(
            [self._exe("mariadb-install-db.exe"), f"--datadir={self.paths.mysql_data}"],
            capture_output=True, cwd=self.paths.mariadb_bin, creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.paths.logs.mkdir(parents=True, exist_ok=True)
        with open(self.log_path, "ab") as log:
            log.write(result.stdout + result.stderr)
        if result.returncode != 0 or not self.is_initialized():
            raise StartupError("mariadb-install-db failed", self.log_path)

    @property
    def files_dir(self) -> Path:
        return self.paths.data / "mysql-files"

    def start(self, port: int) -> None:
        self.port = port
        self.files_dir.mkdir(parents=True, exist_ok=True)
        self._proc = spawn(
            [
                self._exe("mariadbd.exe"),
                f"--defaults-file={self.paths.my_ini}",
                f"--datadir={self.paths.mysql_data}",
                f"--port={port}",
                f"--secure-file-priv={self.files_dir}",
                "--console",
            ],
            self.paths.mariadb_bin, self.log_path, self.job,
        )

    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def wait_ready(self, timeout: float = 180) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if not self.running():
                raise StartupError("mariadbd exited during startup", self.log_path)
            ping = subprocess.run(
                [self._exe("mariadb-admin.exe"), *self._client_args("root"), "--connect-timeout=2", "ping"],
                capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW,
            )
            if ping.returncode == 0:
                return
            time.sleep(0.5)
        raise StartupError("mariadbd did not become ready", self.log_path)

    def _root_password_works(self, password: str) -> bool:
        self._passwords["root"] = password
        try:
            self._run([self._exe("mariadb.exe"), *self._client_args("root"), "-e", "SELECT 1"], "root")
        except DbCommandError:
            return False
        return True

    def bootstrap(self, secrets: Secrets) -> None:
        candidates = dict.fromkeys([root_password(secrets), secrets.db_password, ""])
        if not any(self._root_password_works(candidate) for candidate in candidates):
            raise DbCommandError("cannot authenticate as root")
        stray_hosts = self.query(
            "SELECT Host FROM mysql.global_priv WHERE User='root' AND Host NOT IN ('localhost','127.0.0.1','::1')",
            user="root", database="mysql",
        ).split()
        password = sql_string(secrets.db_password)
        root_secret = sql_string(root_password(secrets))
        statements = [f"DROP USER IF EXISTS 'root'@{sql_string(host)}" for host in stray_hosts]
        statements += [
            f"CREATE DATABASE IF NOT EXISTS {DB_NAME} CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_520_ci",
            f"CREATE USER IF NOT EXISTS '{DB_USER}'@'{HOST}' IDENTIFIED BY {password}",
            f"ALTER USER '{DB_USER}'@'{HOST}' IDENTIFIED BY {password}",
            f"GRANT ALL PRIVILEGES ON {DB_NAME}.* TO '{DB_USER}'@'{HOST}'",
        ]
        statements += [f"ALTER USER 'root'@'{host}' IDENTIFIED BY {root_secret}" for host in LOCAL_ROOT_HOSTS]
        statements.append("FLUSH PRIVILEGES")
        self.query(";\n".join(statements), user="root", database="mysql")
        self.set_passwords(secrets)

    def set_passwords(self, secrets: Secrets) -> None:
        self._passwords["root"] = root_password(secrets)
        self._passwords[DB_USER] = secrets.db_password

    def query(self, sql: str, database: str = DB_NAME, user: str = DB_USER) -> str:
        return self._run(
            [self._exe("mariadb.exe"), *self._client_args(user), "--batch", "--skip-column-names",
             "--default-character-set=utf8mb4", database],
            user, stdin=sql.encode("utf-8"),
        )

    def dump(self, out_file: Path) -> None:
        self._run(
            [self._exe("mariadb-dump.exe"), *self._client_args(DB_USER), "--single-transaction", "--routines",
             "--triggers", "--default-character-set=utf8mb4", DB_NAME],
            DB_USER, stdout_file=out_file,
        )

    def load(self, sql_file: Path) -> None:
        # Runs as the app user: a crafted dump cannot touch other databases or write files.
        self.query(
            f"DROP DATABASE IF EXISTS {DB_NAME}; "
            f"CREATE DATABASE {DB_NAME} CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_520_ci",
            database="information_schema",
        )
        self._run(
            [self._exe("mariadb.exe"), *self._client_args(DB_USER), "--default-character-set=utf8mb4", DB_NAME],
            DB_USER, stdin=sql_file.read_bytes(),
        )

    def server_version(self) -> str:
        output = subprocess.run(
            [self._exe("mariadbd.exe"), "--version"], capture_output=True, text=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).stdout
        match = re.search(r"Ver (\S+)", output)
        return match.group(1) if match else ""

    def upgrade_if_needed(self) -> bool:
        info = self.paths.mysql_data / "mariadb_upgrade_info"
        current = self.server_version()
        recorded = info.read_text(encoding="utf-8", errors="replace").strip("\x00\r\n ") if info.exists() else ""
        if recorded == current:
            return False
        self._run([self._exe("mariadb-upgrade.exe"), *self._client_args("root")], "root")
        return True

    def shutdown(self, timeout: float = 30) -> None:
        if not self.running():
            return
        try:
            self._run([self._exe("mariadb-admin.exe"), *self._client_args("root"), "shutdown"], "root")
        except DbCommandError:
            pass
        try:
            self._proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait(timeout=10)
