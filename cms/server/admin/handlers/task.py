#!/usr/bin/env python3

# Contest Management System - http://cms-dev.github.io/
# Copyright © 2010-2013 Giovanni Mascellani <mascellani@poisson.phc.unipi.it>
# Copyright © 2010-2018 Stefano Maggiolo <s.maggiolo@gmail.com>
# Copyright © 2010-2012 Matteo Boscariol <boscarim@hotmail.com>
# Copyright © 2012-2018 Luca Wehrstedt <luca.wehrstedt@gmail.com>
# Copyright © 2014 Artem Iglikov <artem.iglikov@gmail.com>
# Copyright © 2014 Fabian Gundlach <320pointsguy@gmail.com>
# Copyright © 2016 Myungwoo Chun <mc.tamaki@gmail.com>
# Copyright © 2025 Pasit Sangprachathanarak <ouipingpasit@gmail.com>
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU Affero General Public License as
# published by the Free Software Foundation, either version 3 of the
# License, or (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU Affero General Public License for more details.
#
# You should have received a copy of the GNU Affero General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

"""Task-related handlers for AWS."""

import logging
import traceback
import os
import tempfile
import subprocess

import collections
try:
    collections.MutableMapping
except Exception:
    # Monkey-patch: Tornado 4.5.3 does not work on Python 3.11 by default
    collections.MutableMapping = collections.abc.MutableMapping

import tornado.web

import cms.ai as cms_ai
from cms.ai_grading import AI_GRADING_RULES_FILENAME
from cms.db import Attachment, Dataset, Session, Statement, Submission, Task, Testcase
from cmscommon.datetime import make_datetime
from .base import BaseHandler, SimpleHandler, require_permission

logger = logging.getLogger(__name__)


def run_c_code_on_input(source_code, input_text):
    with tempfile.TemporaryDirectory() as tmpdir:
        source_path = os.path.join(tmpdir, "main.c")
        binary_path = os.path.join(tmpdir, "main")

        with open(source_path, "w", encoding="utf-8") as f:
            f.write(source_code)

        try:
            compile_result = subprocess.run(
                ["gcc", source_path, "-O2", "-std=c11", "-o", binary_path],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=10,
            )
        except Exception as error:
            return {
                "ok": False,
                "stage": "compile",
                "output": str(error),
            }

        if compile_result.returncode != 0:
            return {
                "ok": False,
                "stage": "compile",
                "output": compile_result.stderr,
            }

        try:
            run_result = subprocess.run(
                [binary_path],
                input=input_text,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=2,
            )
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "stage": "run",
                "output": "Execution timed out.",
            }
        except Exception as error:
            return {
                "ok": False,
                "stage": "run",
                "output": str(error),
            }

        if run_result.returncode != 0:
            return {
                "ok": False,
                "stage": "run",
                "output": run_result.stderr,
            }

        return {
            "ok": True,
            "stage": "done",
            "output": run_result.stdout,
        }


class AddTaskHandler(SimpleHandler("add_task.html", permission_all=True)):
    @require_permission(BaseHandler.PERMISSION_ALL)
    def post(self):
        fallback_page = self.url("tasks", "add")

        try:
            attrs = dict()

            self.get_string(attrs, "name", empty=None)
            assert attrs.get("name") is not None, "No task name specified."
            attrs["title"] = attrs["name"]

            # Set default submission format as ["taskname.%l"]
            attrs["submission_format"] = ["%s.%%l" % attrs["name"]]

            # Create the task.
            task = Task(**attrs)
            self.sql_session.add(task)

        except Exception as error:
            self.service.add_notification(
                make_datetime(), "Invalid field(s)", repr(error))
            self.redirect(fallback_page)
            return

        try:
            attrs = dict()

            # Create its first dataset.
            attrs["description"] = "Default"
            attrs["autojudge"] = True
            attrs["task_type"] = "Batch"
            attrs["task_type_parameters"] = ["alone", ["", ""], "diff"]
            attrs["score_type"] = "Sum"
            attrs["score_type_parameters"] = 100
            attrs["task"] = task
            dataset = Dataset(**attrs)
            self.sql_session.add(dataset)

            # Make the dataset active. Life works better that way.
            task.active_dataset = dataset

        except Exception as error:
            self.service.add_notification(
                make_datetime(), "Invalid field(s)", repr(error))
            self.redirect(fallback_page)
            return

        if self.try_commit():
            # Create the task on RWS.
            self.service.proxy_service.reinitialize()
            self.redirect(self.url("task", task.id))
        else:
            self.redirect(fallback_page)


class GenerateTaskFromTextHandler(SimpleHandler("generate_task.html", permission_all=True)):
    """Generate a task definition from a natural language description."""

    @require_permission(BaseHandler.PERMISSION_ALL)
    def get(self):
        self.r_params = self.render_params()
        self.r_params["prompt"] = ""
        self.r_params["ai_result"] = None
        self.r_params["comparison_rows"] = []
        self.r_params["compile_error"] = None
        self.render("generate_task.html", **self.r_params)

    @require_permission(BaseHandler.PERMISSION_ALL)
    def post(self):
        prompt = self.get_argument("prompt", "").strip()

        if not prompt:
            self.service.add_notification(
                make_datetime(),
                "Invalid input",
                "Please provide a problem description or source code."
            )
            self.redirect(self.url("tasks", "generate"))
            return

        action = self.get_argument("action", "")

        if action == "play":
            try:
                result = cms_ai.generate_from_prompt(prompt, mode="tests_only")
            except cms_ai.AIError as error:
                self.service.add_notification(
                    make_datetime(),
                    "AI generation failed",
                    str(error)
                )
                self.redirect(self.url("tasks", "generate"))
                return

            self.r_params = self.render_params()
            self.r_params["prompt"] = prompt
            self.r_params["comparison_rows"] = []
            self.r_params["compile_error"] = None
            self.r_params["ai_result"] = {
                "tests": result.get("tests", []),
                "solution": "",
                "meta": result.get("meta", {}),
                "raw": result,
                "show_outputs": False,
                "can_create_task": False,
            }
            self.render("generate_task.html", **self.r_params)
            return

        if action == "run_user_code":
            code = prompt
            existing_inputs = [x for x in self.get_arguments("existing_input") if x.strip()]

            if not existing_inputs:
                self.service.add_notification(
                    make_datetime(),
                    "No test cases",
                    "Generate test cases first using Play."
                )
                self.redirect(self.url("tasks", "generate"))
                return

            try:
                result = cms_ai.generate_outputs_and_solution_from_inputs(
                    "Use the provided code and inputs only for output comparison.",
                    existing_inputs,
                )
            except cms_ai.AIError as error:
                self.service.add_notification(
                    make_datetime(),
                    "AI generation failed",
                    str(error)
                )
                self.redirect(self.url("tasks", "generate"))
                return

            tests = result.get("tests", [])
            comparison_rows = []
            compile_error = None

            for test in tests:
                input_text = test.get("input", "")
                ai_output = test.get("output", "")

                run_result = run_c_code_on_input(code, input_text)

                if not run_result["ok"]:
                    compile_error = run_result["output"]
                    break

                user_output = run_result["output"]

                comparison_rows.append({
                    "input": input_text,
                    "user_output": user_output,
                    "ai_output": ai_output,
                    "matches": user_output.strip() == ai_output.strip(),
                })

            self.r_params = self.render_params()
            self.r_params["prompt"] = prompt
            self.r_params["comparison_rows"] = comparison_rows
            self.r_params["compile_error"] = compile_error
            self.r_params["ai_result"] = {
                "tests": tests,
                "solution": "",
                "meta": result.get("meta", {}),
                "raw": result,
                "show_outputs": True,
                "can_create_task": False,
            }
            self.render("generate_task.html", **self.r_params)
            return

        if action == "create_task":
            task_name = self.get_argument("task_name", "").strip()
            title = self.get_argument("title", "").strip() or task_name

            if not task_name:
                self.service.add_notification(
                    make_datetime(),
                    "Invalid task name",
                    "Please provide a name for the new task."
                )
                self.redirect(self.url("tasks", "generate"))
                return

            # Task names must be unique.
            if self.sql_session.query(Task).filter(Task.name == task_name).first():
                self.service.add_notification(
                    make_datetime(),
                    "Task already exists",
                    "A task named '%s' already exists." % task_name
                )
                self.redirect(self.url("tasks", "generate"))
                return

            try:
                result = cms_ai.generate_from_prompt(prompt, mode="full")
            except cms_ai.AIError as error:
                self.service.add_notification(
                    make_datetime(),
                    "AI generation failed",
                    str(error)
                )
                self.redirect(self.url("tasks", "generate"))
                return

            # Create the CMS task + default dataset.
            task = Task(name=task_name, title=title)
            task.submission_format = ["%s.%%l" % task_name]
            self.sql_session.add(task)

            dataset = Dataset(
                description="Generated dataset",
                autojudge=True,
                task_type="Batch",
                task_type_parameters=["alone", ["", ""], "diff"],
                score_type="Sum",
                score_type_parameters=100,
                task=task,
            )
            self.sql_session.add(dataset)
            task.active_dataset = dataset

            # Add generated test cases.
            tests = result.get("tests", [])
            for idx, test in enumerate(tests, start=1):
                input_text = test.get("input", "")
                output_text = test.get("output", "")

                input_digest = self.service.file_cacher.put_file_content(
                    input_text.encode("utf-8"),
                    desc="%s input %d" % (task_name, idx)
                )
                output_digest = self.service.file_cacher.put_file_content(
                    output_text.encode("utf-8"),
                    desc="%s output %d" % (task_name, idx)
                )

                testcase = Testcase(
                    dataset=dataset,
                    codename=str(idx),
                    public=True,
                    input=input_digest,
                    output=output_digest,
                )
                self.sql_session.add(testcase)

            # Attach the generated solution if present.
            solution = result.get("solution", "")
            if solution:
                solution_digest = self.service.file_cacher.put_file_content(
                    solution.encode("utf-8"),
                    desc="%s solution" % task_name
                )
                attachment = Attachment(
                    filename="solution.py",
                    digest=solution_digest,
                    task=task,
                )
                self.sql_session.add(attachment)

            if self.try_commit():
                # Reinitialize proxy service so RWS is aware of the new task.
                self.service.proxy_service.reinitialize()
                self.redirect(self.url("task", task.id))
                return

            self.redirect(self.url("tasks", "generate"))
            return

        # Default action: generate preview results.
        existing_inputs = [x for x in self.get_arguments("existing_input") if x.strip()]

        try:
            if existing_inputs:
                result = cms_ai.generate_outputs_and_solution_from_inputs(prompt, existing_inputs)
            else:
                result = cms_ai.generate_from_prompt(prompt, mode="full")
        except cms_ai.AIError as error:
            self.service.add_notification(
                make_datetime(),
                "AI generation failed",
                str(error)
            )
            self.redirect(self.url("tasks", "generate"))
            return

        self.r_params = self.render_params()
        self.r_params["prompt"] = prompt
        self.r_params["comparison_rows"] = []
        self.r_params["compile_error"] = None
        self.r_params["ai_result"] = {
            "tests": result.get("tests", []),
            "solution": result.get("solution", ""),
            "meta": result.get("meta", {}),
            "raw": result,
            "show_outputs": True,
            "can_create_task": True,
        }
        self.render("generate_task.html", **self.r_params)


class TaskHandler(BaseHandler):
    """Task handler, with a POST method to edit the task."""

    @require_permission(BaseHandler.AUTHENTICATED)
    def get(self, task_id):
        task = self.safe_get_item(Task, task_id)
        self.contest = task.contest

        self.r_params = self.render_params()
        self.r_params["task"] = task
        self.r_params["primary_statements"] = task.primary_statements
        self.r_params["ai_grading_rules_filename"] = AI_GRADING_RULES_FILENAME
        self.r_params["submissions"] = \
            self.sql_session.query(Submission)\
                .join(Task).filter(Task.id == task_id)\
                .order_by(Submission.timestamp.desc()).all()
        self.render("task.html", **self.r_params)

    @require_permission(BaseHandler.PERMISSION_ALL)
    def post(self, task_id):
        task = self.safe_get_item(Task, task_id)

        try:
            attrs = task.get_attrs()

            self.get_string(attrs, "name", empty=None)
            self.get_string(attrs, "title")

            assert attrs.get("name") is not None, "No task name specified."

            # Parsing of primary statements checkboxes. Their name is
            # primary_statement_XX, where XX is the language code.
            primary_statements = {}
            for statement in task.statements:
                self.get_bool(primary_statements,
                              "primary_statement_%s" % statement)
            attrs["primary_statements"] = list(sorted([
                k.replace("primary_statement_", "", 1)
                for k in primary_statements
                if primary_statements[k]
            ]))

            self.get_submission_format(attrs)
            self.get_string(attrs, "feedback_level")

            # Process allowed languages
            selected_languages = self.get_arguments("allowed_languages")
            if not selected_languages:
                attrs["allowed_languages"] = None
            else:
                attrs["allowed_languages"] = selected_languages

            self.get_string(attrs, "token_mode")
            self.get_int(attrs, "token_max_number")
            self.get_timedelta_sec(attrs, "token_min_interval")
            self.get_int(attrs, "token_gen_initial")
            self.get_int(attrs, "token_gen_number")
            self.get_timedelta_min(attrs, "token_gen_interval")
            self.get_int(attrs, "token_gen_max")

            self.get_int(attrs, "max_submission_number")
            self.get_int(attrs, "max_user_test_number")
            self.get_timedelta_sec(attrs, "min_submission_interval")
            self.get_timedelta_sec(attrs, "min_user_test_interval")

            self.get_int(attrs, "score_precision")
            self.get_string(attrs, "score_mode")

            # Update the task.
            task.set_attrs(attrs)

        except Exception as error:
            self.service.add_notification(
                make_datetime(), "Invalid field(s)", repr(error))
            self.redirect(self.url("task", task_id))
            return

        for dataset in task.datasets:
            try:
                attrs = dataset.get_attrs()

                self.get_time_limit(attrs, "time_limit_%d" % dataset.id)
                self.get_memory_limit(attrs, "memory_limit_%d" % dataset.id)
                self.get_task_type(attrs, "task_type_%d" % dataset.id,
                                   "TaskTypeOptions_%d_" % dataset.id)
                self.get_score_type(attrs, "score_type_%d" % dataset.id,
                                    "score_type_parameters_%d" % dataset.id)

                dataset.set_attrs(attrs)

            except Exception as error:
                self.service.add_notification(
                    make_datetime(), "Invalid field(s)", repr(error))
                self.redirect(self.url("task", task_id))
                return

            for testcase in dataset.testcases.values():
                testcase.public = bool(self.get_argument(
                    "testcase_%s_public" % testcase.id, False))

            try:
                dataset.score_type_object
            except (AssertionError, ValueError) as error:
                self.application.service.add_notification(
                    make_datetime(), "Invalid score type parameters",
                    str(error))
                self.redirect(self.url("task", task_id))
                return

        if self.try_commit():
            self.service.proxy_service.dataset_updated(
                task_id=task.id)
        self.redirect(self.url("task", task_id))


class AddStatementHandler(BaseHandler):
    """Add a statement to a task."""

    @require_permission(BaseHandler.PERMISSION_ALL)
    def get(self, task_id):
        task = self.safe_get_item(Task, task_id)
        self.contest = task.contest

        self.r_params = self.render_params()
        self.r_params["task"] = task
        self.render("add_statement.html", **self.r_params)

    @require_permission(BaseHandler.PERMISSION_ALL)
    def post(self, task_id):
        fallback_page = self.url("task", task_id, "statements", "add")

        task = self.safe_get_item(Task, task_id)

        language = self.get_argument("language", "")
        if len(language) == 0:
            self.service.add_notification(
                make_datetime(),
                "No language code specified",
                "The language code can be any string.")
            self.redirect(fallback_page)
            return

        statement = self.request.files["statement"][0]
        if not statement["filename"].endswith(".pdf"):
            self.service.add_notification(
                make_datetime(),
                "Invalid task statement",
                "The task statement must be a .pdf file.")
            self.redirect(fallback_page)
            return

        task_name = task.name
        self.sql_session.close()

        try:
            digest = self.service.file_cacher.put_file_content(
                statement["body"],
                "Statement for task %s (lang: %s)" % (task_name, language))
        except Exception as error:
            self.service.add_notification(
                make_datetime(),
                "Task statement storage failed",
                repr(error))
            self.redirect(fallback_page)
            return

        self.sql_session = Session()
        task = self.safe_get_item(Task, task_id)
        self.contest = task.contest

        statement = Statement(language, digest, task=task)
        self.sql_session.add(statement)

        if self.try_commit():
            self.service.scoring_service.invalidate_submission(task_id=task_id)
            self.redirect(self.url("task", task_id))
        else:
            self.redirect(fallback_page)


class StatementHandler(BaseHandler):
    """Delete a statement."""

    @require_permission(BaseHandler.PERMISSION_ALL)
    def delete(self, task_id, statement_id):
        statement = self.safe_get_item(Statement, statement_id)
        task = self.safe_get_item(Task, task_id)

        if task is not statement.task:
            raise tornado.web.HTTPError(404)

        self.sql_session.delete(statement)
        if self.try_commit():
            self.service.scoring_service.invalidate_submission(task_id=task.id)

        self.write("%s" % task.id)


class AddAttachmentHandler(BaseHandler):
    """Add an attachment to a task."""

    @require_permission(BaseHandler.PERMISSION_ALL)
    def get(self, task_id):
        task = self.safe_get_item(Task, task_id)
        self.contest = task.contest

        self.r_params = self.render_params()
        self.r_params["task"] = task
        self.r_params["ai_grading_rules_filename"] = AI_GRADING_RULES_FILENAME
        self.render("add_attachment.html", **self.r_params)

    @require_permission(BaseHandler.PERMISSION_ALL)
    def post(self, task_id):
        fallback_page = self.url("task", task_id, "attachments", "add")

        task = self.safe_get_item(Task, task_id)

        attachment = self.request.files["attachment"][0]
        task_name = task.name
        self.sql_session.close()

        try:
            digest = self.service.file_cacher.put_file_content(
                attachment["body"],
                "Task attachment for %s" % task_name)
        except Exception as error:
            self.service.add_notification(
                make_datetime(),
                "Attachment storage failed",
                repr(error))
            self.redirect(fallback_page)
            return

        self.sql_session = Session()
        task = self.safe_get_item(Task, task_id)

        attachment = Attachment(attachment["filename"], digest, task=task)
        self.sql_session.add(attachment)

        if self.try_commit():
            if attachment.filename == AI_GRADING_RULES_FILENAME:
                self.service.scoring_service.invalidate_submission(task_id=task_id)
            self.redirect(self.url("task", task_id))
        else:
            self.redirect(fallback_page)


class AttachmentHandler(BaseHandler):
    """Delete an attachment."""

    @require_permission(BaseHandler.PERMISSION_ALL)
    def delete(self, task_id, attachment_id):
        attachment = self.safe_get_item(Attachment, attachment_id)
        task = self.safe_get_item(Task, task_id)

        if attachment.task is not task:
            raise tornado.web.HTTPError(404)

        should_invalidate_scores = attachment.filename == AI_GRADING_RULES_FILENAME
        self.sql_session.delete(attachment)
        if self.try_commit() and should_invalidate_scores:
            self.service.scoring_service.invalidate_submission(task_id=task.id)

        self.write("%s" % task.id)


class AddDatasetHandler(BaseHandler):
    """Add a new, clean dataset to a task."""

    @require_permission(BaseHandler.PERMISSION_ALL)
    def get(self, task_id):
        task = self.safe_get_item(Task, task_id)
        self.contest = task.contest

        original_dataset = None
        description = "Default"

        self.r_params = self.render_params()
        self.r_params["task"] = task
        self.r_params["clone_id"] = "new"
        self.r_params["original_dataset"] = original_dataset
        self.r_params["original_dataset_task_type_parameters"] = None
        self.r_params["default_description"] = description
        self.render("add_dataset.html", **self.r_params)

    @require_permission(BaseHandler.PERMISSION_ALL)
    def post(self, task_id):
        fallback_page = self.url("task", task_id, "add_dataset")

        task = self.safe_get_item(Task, task_id)

        try:
            attrs = dict()

            self.get_string(attrs, "description")

            if any(attrs["description"] == d.description
                   for d in task.datasets):
                self.service.add_notification(
                    make_datetime(),
                    "Dataset name %r is already taken." % attrs["description"],
                    "Please choose a unique name for this dataset.")
                self.redirect(fallback_page)
                return

            self.get_time_limit(attrs, "time_limit")
            self.get_memory_limit(attrs, "memory_limit")
            self.get_task_type(attrs, "task_type", "TaskTypeOptions_")
            self.get_score_type(attrs, "score_type", "score_type_parameters")

            attrs["autojudge"] = False
            attrs["task"] = task
            dataset = Dataset(**attrs)
            self.sql_session.add(dataset)

        except Exception as error:
            logger.warning("Invalid field: %s" % traceback.format_exc())
            self.service.add_notification(
                make_datetime(), "Invalid field(s)", repr(error))
            self.redirect(fallback_page)
            return

        if task.active_dataset is None:
            task.active_dataset = dataset

        if self.try_commit():
            self.redirect(self.url("task", task_id))
        else:
            self.redirect(fallback_page)


class TaskListHandler(SimpleHandler("tasks.html")):
    """Get returns the list of all tasks, post perform operations on a specific task."""

    REMOVE = "Remove"

    @require_permission(BaseHandler.AUTHENTICATED)
    def post(self):
        task_id = self.get_argument("task_id")
        operation = self.get_argument("operation")

        if operation == self.REMOVE:
            asking_page = self.url("tasks", task_id, "remove")
            self.redirect(asking_page)
        else:
            self.service.add_notification(
                make_datetime(), "Invalid operation %s" % operation, "")
            self.redirect(self.url("tasks"))


class RemoveTaskHandler(BaseHandler):
    """Get returns a page asking for confirmation, delete actually removes the task from CMS."""

    @require_permission(BaseHandler.PERMISSION_ALL)
    def get(self, task_id):
        task = self.safe_get_item(Task, task_id)
        submission_query = self.sql_session.query(Submission)\
            .filter(Submission.task == task)

        self.render_params_for_remove_confirmation(submission_query)
        self.r_params["task"] = task
        self.render("task_remove.html", **self.r_params)

    @require_permission(BaseHandler.PERMISSION_ALL)
    def delete(self, task_id):
        task = self.safe_get_item(Task, task_id)
        contest_id = task.contest_id
        num = task.num

        self.sql_session.delete(task)
        self.sql_session.flush()

        if contest_id is not None:
            following_tasks = (
                self.sql_session.query(Task)
                .filter(Task.contest_id == contest_id)
                .filter(Task.num > num)
                .order_by(Task.num)
                .all()
            )
            for task in following_tasks:
                task.num -= 1
                self.sql_session.flush()

        if self.try_commit():
            self.service.proxy_service.reinitialize()

        self.write("../../tasks")