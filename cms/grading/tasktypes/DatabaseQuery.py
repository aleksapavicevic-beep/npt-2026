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


class ReferenceSqlError(DockerSqlError): #profesorov sql nije validan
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

    SUBMISSION_SINGLE = "single"
    SUBMISSION_PER_TESTCASE = "per_testcase" #ovo smo dodali da bude po
    #jedan sql fajl za sve testcase-ove

    _ENGINE = ParameterTypeChoice(
        "Database engine",
        "engine",
        "",
        {
            MYSQL8: "MySQL 8.0",
            MSSQL2022: "Microsoft SQL Server 2022",
        },
    )
    #profesor mora da uplodajje schema.sql i populate.sql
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

    _SUBMISSION_MODE = ParameterTypeChoice(
        "Submission mode",
        "submission_mode",
        "",
        {
            SUBMISSION_SINGLE: "One SQL file tested on all testcases",
            SUBMISSION_PER_TESTCASE: "One SQL file per testcase (filename = testcase codename)",
        },#i ovo smo dodali da bi moglo da se preda vise sql zadatak
        #a kao pravi klk i da uporedjuje po imenu
    )

    ACCEPTED_PARAMETERS = [
        _ENGINE,
        _DATABASE_SCRIPTS,
        _QUERY_KIND,
        _ROW_ORDER,
        _SUBMISSION_MODE,
    ]

    testable = False

    @property
    def name(self) -> str:
        """See TaskType.name."""
        return "Database query"

    def __init__(self, parameters): #inicijalizuje task
        if isinstance(parameters, list) and len(parameters) == 4:
            parameters = parameters + [self.SUBMISSION_SINGLE]
        super().__init__(parameters)
        self.engine = self.parameters[0]
        self.schema_filename, self.populate_filename = self.parameters[1]
        self.query_kind = self.parameters[2]
        self.row_order = self.parameters[3]
        self.submission_mode = self.parameters[4] #pamti jesmo li izabrali ovu nasu novu opciju ili staru

    def get_compilation_commands(self, submission_format):
        """See TaskType.get_compilation_commands."""
        sql_languages = set(self.ENGINE_LANGUAGES.values())
        return {
            language.name: [["/bin/true"]] #nema kompajliranja uvijek prolazi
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
        """Accept the SQL file(s) as pseudo-executables."""
        expected_language = self.ENGINE_LANGUAGES[self.engine]
        if job.language != expected_language: #ako je pogrean jezik
            job.success = True
            job.compilation_success = False
            job.text = [
                N_("SQL language does not match the configured database engine.")
            ]
            job.plus = {}
            return

        if self.submission_mode == self.SUBMISSION_PER_TESTCASE:
            if not job.files:
                job.success = True
                job.compilation_success = False
                job.text = [N_("No SQL files submitted.")]
                job.plus = {}
                return
            job.success = True
            job.compilation_success = True
            job.text = [N_("SQL submissions accepted")]
            job.plus = {}
            for codename, submitted_file in job.files.items(): #uzima a.sql,b.sql,c.sql i executable su
                executable_filename = self._real_sql_filename(codename, job.language)
                job.executables[executable_filename] = Executable(
                    executable_filename, submitted_file.digest
                )
        else:
            if not check_files_number(job, 1):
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
        if self.submission_mode == self.SUBMISSION_PER_TESTCASE:
            if not job.executables:
                job.success = True
                job.outcome = "0.0"
                job.text = [N_("No SQL files submitted.")]
                job.plus = {}
                return
        else:
            if not check_executables_number(job, 1):
                return

        started_at = time.monotonic() #sandbox
        work_dir = tempfile.mkdtemp(
            prefix="cms-sql-evaluate-",
            dir=config.global_.temp_dir,
        )
        job.sandboxes.append(work_dir)
        box_success = True

        try:
            schema_sql = self._read_manager_sql( #ucita schema
                job, file_cacher, self.schema_filename
            )
            populate_sql = self._read_manager_sql( #ucita populate
                job, file_cacher, self.populate_filename
            )
            if schema_sql is None or populate_sql is None:
                box_success = False
                return
            #ucita student sql
            if self.submission_mode == self.SUBMISSION_PER_TESTCASE:
                student_sql = self._read_executable_for_testcase(job, file_cacher)
                if student_sql is None:
                    job.outcome = "0.0"
                    job.text = [N_("No SQL file submitted for this testcase.")]
                    job.admin_text = (
                        "Expected a file named '%s' in the submission."
                        % job.operation.testcase_codename
                    )
                    return
            else:
                student_sql = self._read_executable_sql(job, file_cacher)

            if job.only_execution: #izvrsi sql bez poredjenj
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
            #ovo reference ucitava iz testcase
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
                result = self._run_single_result(
                    work_dir,
                    schema_sql,
                    populate_sql,
                    reference_sql,
                    label_prefix="reference",
                    time_limit=time_limit,
                )
                return self._require_tabular_result(
                    result,
                    reference=True,#ako student salje delete a task je select
                    label="Reference query",
                )

            with create_sql_executor(
                self.engine, work_dir, time_limit=time_limit
            ) as executor:
                executor.initialize(schema_sql, populate_sql)
                executor.run_script(reference_sql, label="reference-mutation")
                result = executor.run_script(
                    validation_sql, label="reference-validation"
                )
                return self._require_tabular_result(
                    result,
                    reference=True,
                    label="Validation query",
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
            result = self._run_single_result(
                work_dir,
                schema_sql,
                populate_sql,
                student_sql,
                label_prefix="student",
                time_limit=time_limit,
            )
            return self._require_tabular_result( #profesor mora da da sql koji ce vratiti nesto
                result,
                reference=False,
                label="Submission query",
            )

        with create_sql_executor(
            self.engine, work_dir, time_limit=time_limit
        ) as executor:
            executor.initialize(schema_sql, populate_sql)
            executor.run_script(student_sql, label="student-mutation")
            result = executor.run_script(validation_sql, label="student-validation")
            return self._require_tabular_result(
                result,
                reference=False,
                label="Validation query after submission",
            )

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

    @staticmethod
    def _require_tabular_result(
        result: SqlResult, *, reference: bool, label: str
    ) -> SqlResult:
        if result.columns:
            return result

        message = ( #profesorov sql mora vratiti tabelu
            "%s did not produce a tabular result. Direct SQL tasks must "
            "return a result set, and mutation SQL tasks must provide a "
            "validation SELECT query in the testcase output."
        ) % label
        if reference:
            raise ReferenceSqlError(message)
        raise SqlScriptError(message)

    def _read_manager_sql( #cita managar sql
        self, job, file_cacher: FileCacher, filename: str
    ) -> str | None:
        if not filename:
            return ""
        if not check_manager_present(job, filename):
            return None
        return _decode_sql(file_cacher.get_file_content(job.managers[filename].digest))

    @staticmethod #cita studentvo sql
    def _read_executable_sql(job, file_cacher: FileCacher) -> str:
        executable = next(iter(job.executables.values()))
        return _decode_sql(file_cacher.get_file_content(executable.digest))

    @staticmethod #ovo smo mijenjali, cita a.sql za testcase a
    def _read_executable_for_testcase(job, file_cacher: FileCacher) -> str | None: 
        """Return the SQL for the testcase whose codename matches the executable name.
#executa sql testcase kompatibalan sa imenom koji je student predao
        The executable name is expected to be <testcase_codename>.<extension>,
        e.g. "a.sql" for testcase "a". Returns None if no matching file exists.
        """
        codename = job.operation.testcase_codename
        for name, executable in job.executables.items():
            base = name.rsplit(".", 1)[0] if "." in name else name
            if base == codename:
                return _decode_sql(file_cacher.get_file_content(executable.digest))
        return None

    @staticmethod #pretvara .%l u .sql
    def _real_sql_filename(codename: str, language_name: str | None) -> str:
        if language_name is None or not codename.endswith(".%l"):
            return codename
        language = get_language(language_name)
        return codename.replace(".%l", language.source_extension)

    @staticmethod #brise sandbox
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

#bytes to string
def _decode_sql(content: bytes) -> str:
    return content.decode("utf-8", errors="replace")

#pretvara sql u text output
def _format_result(result: SqlResult) -> str:
    lines = ["\t".join(result.columns)]
    for row in result.rows:
        lines.append("\t".join("NULL" if value is None else value for value in row))
    return "\n".join(lines) + "\n"
