# SQL test examples

These files demonstrate `DatabaseQuery` test layouts.

Use `common/schema.sql` and `common/populate.sql` as dataset managers.

For `select_test`, use direct result mode and `testcase_output_empty.txt`.

For `delete_test`, `update_test`, and `insert_test`, use mutation mode. The
testcase input is the reference mutation, while `testcase_output_validation.sql`
is the validation query that checks the final database state.

Each operation folder contains sample submissions:

- `testcase_input.sql` - reference SQL for the testcase.
- `correct/sqltest.sql` - sample accepted contestant query.
- `wrong/sqltest.sql` - sample rejected contestant query.

Mutation folders also contain `testcase_output_validation.sql`, the query that
is compared after the mutation runs.
