#!/usr/bin/env python3

"""Tests for the DatabaseQuery task type."""

import unittest
from unittest.mock import patch

from cms.grading.sql_docker import MYSQL8, SqlResult, SqlScriptError
from cms.grading.tasktypes.DatabaseQuery import (
    DatabaseQuery,
    ReferenceSqlError,
)


EMPTY_RESULT = SqlResult((), ())


class FakeSqlExecutor:
#lazna verzija pravog objekta da ne bi stalno dizali docker
#ne pokrecemo mysql
    def __init__(self, results):
        self.results = list(results)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def initialize(self, schema_sql, populate_sql):
        pass

    def run_script(self, sql, *, label):
        return self.results.pop(0) #svaki put vrati lazni sql rez


class TestDatabaseQueryResultSets(unittest.TestCase):

    @staticmethod
    def task_type(query_kind):
        return DatabaseQuery([
            MYSQL8,
            ["", ""],
            query_kind,
            DatabaseQuery.ROW_ORDER_IGNORE,
        ])

    def test_result_mode_rejects_empty_reference_result(self):
        task_type = self.task_type(DatabaseQuery.QUERY_KIND_RESULT)

        with patch(
            "cms.grading.tasktypes.DatabaseQuery.create_sql_executor",
            return_value=FakeSqlExecutor([EMPTY_RESULT]),
        ):
            with self.assertRaisesRegex(
                ReferenceSqlError,
                "Reference query did not produce a tabular result",
            ):
                task_type._run_reference("", "", "", "DELETE FROM clan", "", None)
    #provjerava da profesorov sql vraca tabelu
    def test_result_mode_rejects_empty_submission_result(self):
        task_type = self.task_type(DatabaseQuery.QUERY_KIND_RESULT)

        with patch(
            "cms.grading.tasktypes.DatabaseQuery.create_sql_executor",
            return_value=FakeSqlExecutor([EMPTY_RESULT]),
        ):
            with self.assertRaisesRegex(
                SqlScriptError,
                "Submission query did not produce a tabular result",
            ):
                task_type._run_student("", "", "", "DELETE FROM clan", "", None)
    #za studenta
    def test_mutation_mode_rejects_empty_validation_result(self):
        task_type = self.task_type(DatabaseQuery.QUERY_KIND_MUTATION)

        with patch(
            "cms.grading.tasktypes.DatabaseQuery.create_sql_executor",
            return_value=FakeSqlExecutor([EMPTY_RESULT, EMPTY_RESULT]),
        ):
            with self.assertRaisesRegex(
                ReferenceSqlError,
                "Validation query did not produce a tabular result",
            ):
                task_type._run_reference(
                    "", "", "", "DELETE FROM clan", "UPDATE clan SET cid = cid",
                    None
                )
                #ovo gore
    #ovdje validiramo delete/update taskove
    #mora postati validation select
    #i validation query mora vratiti tabelarni rezulatta
    def test_select_with_columns_and_no_rows_is_valid(self):
        task_type = self.task_type(DatabaseQuery.QUERY_KIND_RESULT)
        expected = SqlResult(("ime",), ())

        with patch(
            "cms.grading.tasktypes.DatabaseQuery.create_sql_executor",
            return_value=FakeSqlExecutor([expected]),
        ):
            actual = task_type._run_reference(
                "", "", "", "SELECT ime FROM clan WHERE 1 = 0", "", None
            )

        self.assertEqual(actual, expected)
    #prazan select rezultat je validan isto

if __name__ == "__main__":
    unittest.main()
