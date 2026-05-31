#!/usr/bin/env python3

"""Docker-backed helpers for evaluating SQL submissions."""

from __future__ import annotations

from dataclasses import dataclass
import logging
import os
import subprocess
import time
import uuid

from cms import config


logger = logging.getLogger(__name__)


MYSQL8 = "mysql8"
MSSQL2022 = "mssql2022"


class DockerSqlError(Exception):
    """Base class for SQL Docker execution failures."""


class DockerSqlInfrastructureError(DockerSqlError):
    """The Docker engine or database container failed."""


class SqlScriptError(DockerSqlError):
    """A SQL script failed inside a running database container."""

    def __init__(self, message: str, *, stdout: str = "", stderr: str = ""):
        super().__init__(message)
        self.stdout = stdout
        self.stderr = stderr


@dataclass(frozen=True)
class SqlResult:
    """A tabular SQL result."""

    columns: tuple[str, ...]
    rows: tuple[tuple[str | None, ...], ...]

    def normalized(self, respect_row_order: bool) -> "SqlResult":
        """Return a comparable result, optionally sorting rows."""
        if respect_row_order:
            return self
        return SqlResult(self.columns, tuple(sorted(self.rows, key=_row_key)))


def compare_results(
    expected: SqlResult, actual: SqlResult, *, respect_row_order: bool
) -> tuple[bool, str | None]:
    """Compare two SQL results and return an optional mismatch summary."""
    if expected.columns != actual.columns:
        return False, (
            "Column mismatch. Expected %r, received %r."
            % (expected.columns, actual.columns)
        )

    expected = expected.normalized(respect_row_order)
    actual = actual.normalized(respect_row_order)
    if expected.rows != actual.rows:
        return False, (
            "Row mismatch. Expected %d row(s), received %d row(s)."
            % (len(expected.rows), len(actual.rows))
        )

    return True, None


def create_sql_executor(
    engine: str, work_dir: str, *, time_limit: float | None = None
) -> "DockerSqlExecutor":
    """Create a Docker SQL executor for the requested database engine."""
    if engine == MYSQL8:
        return MySQL8Executor(work_dir, time_limit=time_limit)
    if engine == MSSQL2022:
        return MSSQL2022Executor(work_dir, time_limit=time_limit)
    raise ValueError("Unknown SQL engine %r" % engine)


def check_docker_available(docker_bin: str | None = None) -> bool:
    """Return True if the Docker daemon is reachable."""
    if docker_bin is None:
        docker_bin = str(_database_config_value("docker_bin", "docker"))
    try:
        result = subprocess.run(
            [docker_bin, "info"],
            capture_output=True,
            timeout=5.0,
        )
        return result.returncode == 0
    except Exception:
        return False


def cleanup_stale_containers(docker_bin: str | None = None) -> None:
    """Remove cms-sql-* containers left by a previous Worker crash."""
    if docker_bin is None:
        docker_bin = str(_database_config_value("docker_bin", "docker"))
    try:
        result = subprocess.run(
            [docker_bin, "ps", "--all",
             "--filter", "name=cms-sql-",
             "--format", "{{.Names}}"],
            capture_output=True,
            timeout=10.0,
        )
        names = [
            n for n in result.stdout.decode("utf-8", errors="replace").splitlines()
            if n.startswith("cms-sql-")
        ]
        for name in names:
            subprocess.run(
                [docker_bin, "rm", "-f", name],
                capture_output=True,
                timeout=15.0,
            )
            logger.info("Cleaned up stale SQL container %s.", name)
    except Exception:
        logger.warning("Could not clean up stale SQL containers.", exc_info=True)


def ensure_images_pulled(docker_bin: str | None = None) -> None:
    """Pull required database images if they are not already available locally.

    Called at Worker startup so evaluations do not time out waiting for a
    first-time image download during an actual submission.
    """
    if docker_bin is None:
        docker_bin = str(_database_config_value("docker_bin", "docker"))
    mysql_image = str(_database_config_value("mysql8_image", "mysql:8.0"))
    _pull_image_if_missing(docker_bin, mysql_image)


def _pull_image_if_missing(docker_bin: str, image: str) -> None:
    """Pull *image* from Docker Hub if it is not present in the local cache."""
    try:
        probe = subprocess.run(
            [docker_bin, "image", "inspect", image],
            capture_output=True,
            timeout=10.0,
        )
        if probe.returncode == 0:
            logger.info("Docker image %s already present locally.", image)
            return
        logger.info(
            "Docker image %s not found locally — pulling now "
            "(this may take several minutes on first run).", image
        )
        subprocess.run(
            [docker_bin, "pull", image],
            timeout=600.0,
            check=True,
        )
        logger.info("Successfully pulled Docker image %s.", image)
    except subprocess.CalledProcessError:
        logger.warning(
            "Failed to pull Docker image %s. "
            "SQL evaluations may time out on the first submission.", image
        )
    except Exception:
        logger.warning(
            "Unexpected error while pulling Docker image %s.", image,
            exc_info=True
        )


def _row_key(row: tuple[str | None, ...]) -> tuple[str, ...]:
    return tuple("\0" if value is None else "\1" + value for value in row)


def _database_config_value(name: str, default):
    database_sandbox_config = getattr(config, "database_sandbox", None)
    return getattr(database_sandbox_config, name, default)


def _decode(data: bytes) -> str:
    return data.decode("utf-8", errors="replace")


def _truncate(value: str, limit: int = 4096) -> str:
    if len(value) <= limit:
        return value
    return value[:limit] + "\n[truncated]"


def _format_process_output(stdout: str, stderr: str) -> str:
    parts = []
    if stdout.strip():
        parts.append("stdout:\n%s" % _truncate(stdout.strip()))
    if stderr.strip():
        parts.append("stderr:\n%s" % _truncate(stderr.strip()))
    return "\n\n".join(parts) if parts else "No output."


def _redact_command(args: list[str]) -> str:
    redacted = []
    redact_next = False
    for arg in args:
        if redact_next:
            redacted.append("***")
            redact_next = False
            continue
        if arg in {"-P", "--password"}:
            redacted.append(arg)
            redact_next = True
        elif arg.startswith("-p") and len(arg) > 2:
            redacted.append("-p***")
        elif "PASSWORD=" in arg:
            key, _separator, _value = arg.partition("=")
            redacted.append("%s=***" % key)
        else:
            redacted.append(arg)
    return " ".join(redacted)


def _is_infrastructure_label(label: str) -> bool:
    return label in {
        "docker-run",
        "docker-rm",
        "readiness",
        "find-sqlcmd",
        "create-database",
    }


class DockerSqlExecutor:
    """Base class for one disposable database container."""

    engine = ""
    database_name = "cms_eval"

    def __init__(self, work_dir: str, *, time_limit: float | None = None):
        self.work_dir = work_dir
        self.docker = _database_config_value("docker_bin", "docker")
        self.startup_timeout_s = float(
            _database_config_value("startup_timeout_s", 60.0)
        )
        default_query_timeout_s = float(
            _database_config_value("query_timeout_s", 10.0)
        )
        self.query_timeout_s = float(time_limit or default_query_timeout_s)
        self.query_timeout_s = max(self.query_timeout_s, 1.0)
        self.container_memory = _database_config_value("container_memory", None)
        self.container_name = "cms-sql-%s-%s" % (
            self.engine,
            uuid.uuid4().hex[:16],
        )
        self.started = False

    def __enter__(self) -> "DockerSqlExecutor":
        self.start()
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.stop()

    def start(self):
        raise NotImplementedError

    def initialize(self, schema_sql: str, populate_sql: str):
        if schema_sql.strip():
            self.run_script(schema_sql, label="schema")
        if populate_sql.strip():
            self.run_script(populate_sql, label="populate")

    def run_script(self, sql: str, *, label: str) -> SqlResult:
        raise NotImplementedError

    def stop(self):
        if not self.started:
            return
        command = [self.docker, "rm", "-f", self.container_name]
        try:
            self._run(command, label="docker-rm", check=False, timeout=15.0)
        except DockerSqlError:
            logger.warning(
                "Failed to remove SQL container %s.",
                self.container_name,
                exc_info=True,
            )
        self.started = False

    def _docker_run_base(self) -> list[str]:
        command = [
            self.docker,
            "run",
            "--detach",
            "--rm",
            "--network",
            "none",
            "--name",
            self.container_name,
        ]
        if self.container_memory:
            command.extend(["--memory", str(self.container_memory)])
        return command

    def _run(
        self,
        command: list[str],
        *,
        label: str,
        input_text: str | None = None,
        check: bool = True,
        timeout: float | None = None,
    ) -> subprocess.CompletedProcess:
        input_bytes = None if input_text is None else input_text.encode("utf-8")
        timeout = self.query_timeout_s if timeout is None else timeout
        try:
            completed = subprocess.run(
                command,
                input=input_bytes,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=timeout,
                cwd=self.work_dir,
            )
        except subprocess.TimeoutExpired as error:
            self._write_timeout_log(label, error)
            if _is_infrastructure_label(label) or not check:
                raise DockerSqlInfrastructureError(
                    "SQL Docker command timed out."
                ) from error
            raise SqlScriptError("SQL execution timed out.") from error
        except OSError as error:
            raise DockerSqlInfrastructureError(str(error)) from error

        self._write_process_log(label, completed)

        if check and completed.returncode != 0:
            stdout = _decode(completed.stdout)
            stderr = _decode(completed.stderr)
            if _is_infrastructure_label(label):
                raise DockerSqlInfrastructureError(
                    _format_process_output(stdout, stderr)
                )
            raise SqlScriptError(
                _format_process_output(stdout, stderr),
                stdout=stdout,
                stderr=stderr,
            )

        return completed

    def _wait_until_ready(self):
        deadline = time.monotonic() + self.startup_timeout_s
        last_output = ""
        while time.monotonic() < deadline:
            completed = self._readiness_probe()
            if completed.returncode == 0:
                return
            last_output = _format_process_output(
                _decode(completed.stdout), _decode(completed.stderr)
            )
            time.sleep(1.0)
        raise DockerSqlInfrastructureError(
            "Database container did not become ready: %s" % last_output
        )

    def _readiness_probe(self) -> subprocess.CompletedProcess:
        raise NotImplementedError

    def _write_process_log(self, label: str, completed: subprocess.CompletedProcess):
        safe_label = label.replace("/", "_")
        path = os.path.join(self.work_dir, "%s.log" % safe_label)
        with open(path, "ab") as log_file:
            log_file.write(b"$ ")
            log_file.write(_redact_command(completed.args).encode("utf-8", "replace"))
            log_file.write(b"\n\n[stdout]\n")
            log_file.write(completed.stdout)
            log_file.write(b"\n[stderr]\n")
            log_file.write(completed.stderr)
            log_file.write(b"\n[returncode] %d\n" % completed.returncode)

    def _write_timeout_log(self, label: str, error: subprocess.TimeoutExpired):
        safe_label = label.replace("/", "_")
        path = os.path.join(self.work_dir, "%s.timeout.log" % safe_label)
        with open(path, "ab") as log_file:
            log_file.write(b"$ ")
            log_file.write(_redact_command(error.cmd).encode("utf-8", "replace"))
            log_file.write(b"\n\nTimed out after %s seconds.\n" % error.timeout)
            if error.stdout:
                log_file.write(b"\n[stdout]\n")
                log_file.write(error.stdout)
            if error.stderr:
                log_file.write(b"\n[stderr]\n")
                log_file.write(error.stderr)


class MySQL8Executor(DockerSqlExecutor):
    """Docker executor for MySQL 8.0."""

    engine = MYSQL8

    def __init__(self, work_dir: str, *, time_limit: float | None = None):
        super().__init__(work_dir, time_limit=time_limit)
        self.image = _database_config_value("mysql8_image", "mysql:8.0")
        self.root_password = _database_config_value(
            "mysql8_root_password", "cmsroot"
        )

    def start(self):
        command = self._docker_run_base()
        command.extend([
            "-e",
            "MYSQL_ROOT_PASSWORD=%s" % self.root_password,
            "-e",
            "MYSQL_DATABASE=%s" % self.database_name,
            self.image,
        ])
        self._run(
            command,
            label="docker-run",
            timeout=self.startup_timeout_s,
        )
        self.started = True
        self._wait_until_ready()

    def run_script(self, sql: str, *, label: str) -> SqlResult:
        command = [
            self.docker,
            "exec",
            "-i",
            self.container_name,
            "mysql",
            "--protocol=tcp",
            "-h127.0.0.1",
            "-uroot",
            "-p%s" % self.root_password,
            "--default-character-set=utf8mb4",
            "--batch",
            "--raw",
            "--column-names",
            self.database_name,
        ]
        completed = self._run(command, label=label, input_text=sql)
        return _parse_tabular_output(_decode(completed.stdout), null_token="NULL")

    def _readiness_probe(self) -> subprocess.CompletedProcess:
        command = [
            self.docker,
            "exec",
            self.container_name,
            "mysqladmin",
            "ping",
            "-h127.0.0.1",
            "-uroot",
            "-p%s" % self.root_password,
        ]
        return self._run(command, label="readiness", check=False, timeout=5.0)


class MSSQL2022Executor(DockerSqlExecutor):
    """Docker executor for Microsoft SQL Server 2022."""

    engine = MSSQL2022

    def __init__(self, work_dir: str, *, time_limit: float | None = None):
        super().__init__(work_dir, time_limit=time_limit)
        self.image = _database_config_value(
            "mssql2022_image",
            "mcr.microsoft.com/mssql/server:2022-latest",
        )
        self.sa_password = _database_config_value(
            "mssql2022_sa_password", "CMS_Strong_Passw0rd!"
        )
        self.sqlcmd_path = _database_config_value("mssql_sqlcmd_path", "")

    def start(self):
        command = self._docker_run_base()
        command.extend([
            "-e",
            "ACCEPT_EULA=Y",
            "-e",
            "MSSQL_SA_PASSWORD=%s" % self.sa_password,
            self.image,
        ])
        self._run(
            command,
            label="docker-run",
            timeout=self.startup_timeout_s,
        )
        self.started = True
        self._wait_until_ready()
        self._create_database()

    def run_script(self, sql: str, *, label: str) -> SqlResult:
        completed = self._run(
            self._sqlcmd_command(database=self.database_name),
            label=label,
            input_text="SET NOCOUNT ON;\n" + sql,
        )
        return _parse_sqlcmd_output(_decode(completed.stdout))

    def _readiness_probe(self) -> subprocess.CompletedProcess:
        self._ensure_sqlcmd_path()
        if not self.sqlcmd_path:
            return subprocess.CompletedProcess([], 1, b"", b"sqlcmd not found")
        return self._run(
            self._sqlcmd_command(database="master", timeout_s=3),
            label="readiness",
            input_text="SELECT 1;\n",
            check=False,
            timeout=5.0,
        )

    def _create_database(self):
        escaped_database_name = self.database_name.replace("]", "]]")
        sql = (
            "IF DB_ID(N'%s') IS NULL CREATE DATABASE [%s];\n"
            % (self.database_name.replace("'", "''"), escaped_database_name)
        )
        self._run(
            self._sqlcmd_command(database="master"),
            label="create-database",
            input_text=sql,
        )

    def _ensure_sqlcmd_path(self):
        if self.sqlcmd_path:
            return
        for candidate in [
            "/opt/mssql-tools18/bin/sqlcmd",
            "/opt/mssql-tools/bin/sqlcmd",
            "/usr/bin/sqlcmd",
        ]:
            completed = self._run(
                [self.docker, "exec", self.container_name, "test", "-x", candidate],
                label="find-sqlcmd",
                check=False,
                timeout=5.0,
            )
            if completed.returncode == 0:
                self.sqlcmd_path = candidate
                return

    def _sqlcmd_command(
        self, *, database: str, timeout_s: int | None = None
    ) -> list[str]:
        self._ensure_sqlcmd_path()
        if not self.sqlcmd_path:
            raise DockerSqlInfrastructureError(
                "sqlcmd not found in the MSSQL container. "
                "Set mssql_sqlcmd_path in [database_sandbox] config."
            )
        timeout_s = timeout_s or int(self.query_timeout_s)
        return [
            self.docker,
            "exec",
            "-i",
            self.container_name,
            self.sqlcmd_path,
            "-C",
            "-S",
            "localhost",
            "-U",
            "sa",
            "-P",
            self.sa_password,
            "-d",
            database,
            "-b",
            "-r",
            "1",
            "-W",
            "-s",
            "\t",
            "-h",
            "1",
            "-y",
            "0",
            "-Y",
            "0",
            "-t",
            str(timeout_s),
        ]


def _parse_tabular_output(text: str, *, null_token: str | None = None) -> SqlResult:
    lines = [line.rstrip("\r") for line in text.splitlines()]
    lines = [line for line in lines if line.strip() != ""]
    if not lines:
        return SqlResult((), ())

    columns = tuple(lines[0].split("\t"))
    rows = tuple(
        tuple(_parse_cell(cell, null_token) for cell in line.split("\t"))
        for line in lines[1:]
    )
    return SqlResult(columns, rows)


def _parse_sqlcmd_output(text: str) -> SqlResult:
    lines = [line.rstrip("\r") for line in text.splitlines()]
    lines = [
        line for line in lines
        if line.strip() and not _is_sqlcmd_rows_affected_line(line)
    ]
    if not lines:
        return SqlResult((), ())

    result = SqlResult((), ())
    for index, line in enumerate(lines):
        if not _is_sqlcmd_separator_line(line) or index == 0:
            continue
        columns = tuple(part.strip() for part in lines[index - 1].split("\t"))
        rows = []
        for row_line in lines[index + 1:]:
            if _is_sqlcmd_separator_line(row_line):
                break
            rows.append(tuple(_parse_cell(part.strip(), "NULL")
                              for part in row_line.split("\t")))
        result = SqlResult(columns, tuple(rows))
    return result


def _parse_cell(value: str, null_token: str | None) -> str | None:
    if null_token is not None and value == null_token:
        return None
    return value


def _is_sqlcmd_separator_line(line: str) -> bool:
    stripped = line.replace("\t", "").replace("-", "").strip()
    return stripped == "" and "-" in line


def _is_sqlcmd_rows_affected_line(line: str) -> bool:
    stripped = line.strip()
    return stripped.startswith("(") and (
        stripped.endswith("rows affected)")
        or stripped.endswith("row affected)")
    )
