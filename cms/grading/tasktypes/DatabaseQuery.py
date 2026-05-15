#!/usr/bin/env python3

"""Task type for SQL query evaluation against disposable databases."""

from __future__ import annotations

import logging
import os
import shutil
import tarfile
import tempfile
import time

from cms import config
from cms.db import Executable
from cms.db.filecacher import FileCacher
from cms.grading.languagemanager import LANGUAGES, get_language
from cms.grading.ParameterTypes import (
    ParameterTypeChoice,
    ParameterTypeCollection,
    ParameterTypeString,
)
from cms.grading.sql_docker import (
    DockerSqlError,
    DockerSqlInfrastructureError,
    MSSQL2022,
    MYSQL8,
    SqlResult,
    SqlScriptError,
    compare_results,
    create_sql_executor,
)
from cms.grading.steps import EVALUATION_MESSAGES
from cms.grading.tasktypes import TaskType, check_executables_number, \
    check_files_number, check_manager_present


logger = logging.getLogger(__name__)


def N_(message):
    return message


class ReferenceSqlError(DockerSqlError):
    """The dataset's reference or validation SQL is invalid."""


class DatabaseQuery(TaskType):
    """Evaluate SQL submissions on a freshly seeded database.

    Dataset managers hold the schema and populate scripts. Each testcase uses
    its input file as the reference SQL. For mutation tasks, each testcase
    output file contains the validation SQL executed after both the reference
    and contestant scripts.
    """

    ENGINE_LANGUAGES = {
        MYSQL8: "SQL / MySQL 8.0",
        MSSQL2022: "SQL / Microsoft SQL Server 2022",
    }

    QUERY_KIND_RESULT = "result"
    QUERY_KIND_MUTATION = "mutation"

    ROW_ORDER_IGNORE = "ignore"
    ROW_ORDER_RESPECT = "respect"

    _ENGINE = ParameterTypeChoice(
        "Database engine",
        "engine",
        "",
        {
            MYSQL8: "MySQL 8.0",
            MSSQL2022: "Microsoft SQL Server 2022",
        },
    )

    _DATABASE_SCRIPTS = ParameterTypeCollection(
        "Database scripts",
        "scripts",
        "",
        [
            ParameterTypeString("Schema manager filename", "schema", ""),
            ParameterTypeString("Populate manager filename", "populate", ""),
        ],
    )

    _QUERY_KIND = ParameterTypeChoice(
        "SQL evaluation mode",
        "query_kind",
        "",
        {
            QUERY_KIND_RESULT: "Compare the submitted query result directly",
            QUERY_KIND_MUTATION: "Run mutation, then compare validation query",
        },
    )

    _ROW_ORDER = ParameterTypeChoice(
        "Row order",
        "row_order",
        "",
        {
            ROW_ORDER_IGNORE: "Ignore row order",
            ROW_ORDER_RESPECT: "Respect row order",
        },
    )

    ACCEPTED_PARAMETERS = [
        _ENGINE,
        _DATABASE_SCRIPTS,
        _QUERY_KIND,
        _ROW_ORDER,
    ]

    testable = False

    @property
    def name(self) -> str:
        """See TaskType.name."""
        return "Database query"

    def __init__(self, parameters):
        super().__init__(parameters)
        self.engine = self.parameters[0]
        self.schema_filename, self.populate_filename = self.parameters[1]
        self.query_kind = self.parameters[2]
        self.row_order = self.parameters[3]

    def get_compilation_commands(self, submission_format):
        """See TaskType.get_compilation_commands."""
        sql_languages = set(self.ENGINE_LANGUAGES.values())
        return {
            language.name: [["/bin/true"]]
            for language in LANGUAGES
            if language.name in sql_languages
        }

    def get_user_managers(self):
        """See TaskType.get_user_managers."""
        return []

    def get_auto_managers(self):
        """See TaskType.get_auto_managers."""
        return []

    def compile(self, job, file_cacher: FileCacher):
        """Accept the SQL file as a pseudo-executable."""
        if not check_files_number(job, 1):
            return

        expected_language = self.ENGINE_LANGUAGES[self.engine]
        if job.language != expected_language:
            job.success = True
            job.compilation_success = False
            job.text = [
                N_("SQL language does not match the configured database engine.")
            ]
            job.plus = {}
            return

        codename, submitted_file = next(iter(job.files.items()))
        executable_filename = self._real_sql_filename(codename, job.language)

        job.success = True
        job.compilation_success = True
        job.text = [N_("SQL submission accepted")]
        job.plus = {}
        job.executables[executable_filename] = Executable(
            executable_filename, submitted_file.digest
        )

    def evaluate(self, job, file_cacher: FileCacher):
        """See TaskType.evaluate."""
        if not check_executables_number(job, 1):
            return

        started_at = time.monotonic()
        work_dir = tempfile.mkdtemp(
            prefix="cms-sql-evaluate-",
            dir=config.global_.temp_dir,
        )
        job.sandboxes.append(work_dir)
        box_success = True

        try:
            schema_sql = self._read_manager_sql(
                job, file_cacher, self.schema_filename
            )
            populate_sql = self._read_manager_sql(
                job, file_cacher, self.populate_filename
            )
            if schema_sql is None or populate_sql is None:
                box_success = False
                return

            student_sql = self._read_executable_sql(job, file_cacher)

            if job.only_execution:
                result = self._run_single_result(
                    work_dir,
                    schema_sql,
                    populate_sql,
                    student_sql,
                    label_prefix="student",
                    time_limit=job.time_limit,
                )
                job.outcome = "0.0"
                job.text = [N_("Execution completed successfully")]
                job.admin_text = None
                if job.get_output:
                    job.user_output = file_cacher.put_file_content(
                        _format_result(result).encode("utf-8"),
                        "SQL output in job %s" % job.info,
                    )
                return

            reference_sql = _decode_sql(file_cacher.get_file_content(job.input))
            validation_sql = _decode_sql(file_cacher.get_file_content(job.output))

            expected = self._run_reference(
                work_dir,
                schema_sql,
                populate_sql,
                reference_sql,
                validation_sql,
                job.time_limit,
            )
            actual = self._run_student(
                work_dir,
                schema_sql,
                populate_sql,
                student_sql,
                validation_sql,
                job.time_limit,
            )

            correct, mismatch = compare_results(
                expected,
                actual,
                respect_row_order=self.row_order == self.ROW_ORDER_RESPECT,
            )
            job.outcome = "1.0" if correct else "0.0"
            job.text = [
                EVALUATION_MESSAGES.get("success").message
                if correct
                else EVALUATION_MESSAGES.get("wrong").message
            ]
            job.admin_text = mismatch

        except ReferenceSqlError as error:
            box_success = False
            job.success = False
            job.outcome = None
            job.text = None
            job.admin_text = str(error)
            logger.warning("SQL reference evaluation failed.", exc_info=True)
        except SqlScriptError as error:
            job.outcome = "0.0"
            job.text = [N_("SQL execution failed")]
            job.admin_text = str(error)
        except DockerSqlInfrastructureError as error:
            box_success = False
            job.success = False
            job.outcome = None
            job.text = None
            job.admin_text = str(error)
            logger.warning("SQL Docker infrastructure failed.", exc_info=True)
        except DockerSqlError as error:
            box_success = False
            job.success = False
            job.outcome = None
            job.text = None
            job.admin_text = str(error)
            logger.warning("SQL evaluation failed.", exc_info=True)
        finally:
            elapsed = time.monotonic() - started_at
            if job.plus is None:
                job.plus = {}
            job.plus.update({
                "execution_time": elapsed,
                "execution_wall_clock_time": elapsed,
                "execution_memory": None,
            })
            if job.success is None:
                job.success = box_success
            self._cleanup_work_dir(work_dir, file_cacher, job, box_success)

    def _run_reference(
        self,
        work_dir: str,
        schema_sql: str,
        populate_sql: str,
        reference_sql: str,
        validation_sql: str,
        time_limit: float | None,
    ) -> SqlResult:
        try:
            if not self._uses_validation_query(validation_sql):
                return self._run_single_result(
                    work_dir,
                    schema_sql,
                    populate_sql,
                    reference_sql,
                    label_prefix="reference",
                    time_limit=time_limit,
                )

            with create_sql_executor(
                self.engine, work_dir, time_limit=time_limit
            ) as executor:
                executor.initialize(schema_sql, populate_sql)
                executor.run_script(reference_sql, label="reference-mutation")
                return executor.run_script(
                    validation_sql, label="reference-validation"
                )
        except SqlScriptError as error:
            raise ReferenceSqlError(str(error)) from error

    def _run_student(
        self,
        work_dir: str,
        schema_sql: str,
        populate_sql: str,
        student_sql: str,
        validation_sql: str,
        time_limit: float | None,
    ) -> SqlResult:
        if not self._uses_validation_query(validation_sql):
            return self._run_single_result(
                work_dir,
                schema_sql,
                populate_sql,
                student_sql,
                label_prefix="student",
                time_limit=time_limit,
            )

        with create_sql_executor(
            self.engine, work_dir, time_limit=time_limit
        ) as executor:
            executor.initialize(schema_sql, populate_sql)
            executor.run_script(student_sql, label="student-mutation")
            return executor.run_script(validation_sql, label="student-validation")

    def _uses_validation_query(self, validation_sql: str) -> bool:
        if validation_sql.strip():
            return True
        if self.query_kind == self.QUERY_KIND_MUTATION:
            raise ReferenceSqlError(
                "Mutation SQL tasks require a validation query in "
                "testcase output."
            )
        return False

    def _run_single_result(
        self,
        work_dir: str,
        schema_sql: str,
        populate_sql: str,
        sql: str,
        *,
        label_prefix: str,
        time_limit: float | None,
    ) -> SqlResult:
        with create_sql_executor(
            self.engine, work_dir, time_limit=time_limit
        ) as executor:
            executor.initialize(schema_sql, populate_sql)
            return executor.run_script(sql, label="%s-query" % label_prefix)

    def _read_manager_sql(
        self, job, file_cacher: FileCacher, filename: str
    ) -> str | None:
        if not filename:
            return ""
        if not check_manager_present(job, filename):
            return None
        return _decode_sql(file_cacher.get_file_content(job.managers[filename].digest))

    @staticmethod
    def _read_executable_sql(job, file_cacher: FileCacher) -> str:
        executable = next(iter(job.executables.values()))
        return _decode_sql(file_cacher.get_file_content(executable.digest))

    @staticmethod
    def _real_sql_filename(codename: str, language_name: str | None) -> str:
        if language_name is None or not codename.endswith(".%l"):
            return codename
        language = get_language(language_name)
        return codename.replace(".%l", language.source_extension)

    @staticmethod
    def _cleanup_work_dir(
        work_dir: str, file_cacher: FileCacher, job, success: bool
    ):
        if job.archive_sandbox:
            with tempfile.TemporaryFile(dir=config.global_.temp_dir) as archive:
                with tarfile.open(fileobj=archive, mode="w:gz") as tar_file:
                    tar_file.add(work_dir, arcname=os.path.basename(work_dir))
                archive.seek(0)
                digest = file_cacher.put_file_from_fobj(
                    archive, "SQL sandbox %s" % work_dir
                )
                job.sandbox_digests[work_dir] = digest

        if not success:
            logger.warning("SQL sandbox %s kept because job failed.", work_dir)

        delete = success and not config.worker.keep_sandbox and not job.keep_sandbox
        if delete:
            shutil.rmtree(work_dir, ignore_errors=True)


def _decode_sql(content: bytes) -> str:
    return content.decode("utf-8", errors="replace")


def _format_result(result: SqlResult) -> str:
    lines = ["\t".join(result.columns)]
    for row in result.rows:
        lines.append("\t".join("NULL" if value is None else value for value in row))
    return "\n".join(lines) + "\n"
