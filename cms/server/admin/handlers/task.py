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
import re
import traceback

import collections
try:
    collections.MutableMapping
except Exception:
    collections.MutableMapping = collections.abc.MutableMapping

import tornado.web

import cms.ai as cms_ai
from cms.ai_grading import AI_GRADING_RULES_FILENAME
from cms.db import Attachment, Dataset, Session, Statement, Submission, Task, Testcase
from cmscommon.datetime import make_datetime
from .base import BaseHandler, SimpleHandler, require_permission
from ..code_runner import run_generator_and_solution_multiple
from ..pdf_utils import text_to_pdf_bytes

logger = logging.getLogger(__name__)


def _normalize_generation_language(language):
    if not language:
        return "c"

    normalized = language.strip().lower()

    aliases = {
        "c++": "cpp",
        "cc": "cpp",
        "cxx": "cpp",
        "py": "python",
    }

    if normalized in aliases:
        return aliases[normalized]

    if normalized in ("c", "cpp", "python", "java"):
        return normalized

    return "c"


def _language_label(language):
    normalized = _normalize_generation_language(language)

    labels = {
        "c": "C",
        "cpp": "C++",
        "python": "Python",
        "java": "Java",
    }

    return labels.get(normalized, "C")


def _extract_possible_constraints_hint(prompt):
    lines = [line.strip() for line in prompt.splitlines() if line.strip()]
    constraint_like = []

    patterns = [
        r"<=",
        r">=",
        r"\bconstraint\b",
        r"\bconstraints\b",
        r"\bat most\b",
        r"\bat least\b",
        r"\bbetween\b",
        r"\bup to\b",
        r"\bno more than\b",
        r"\blength\b",
        r"\bsize\b",
        r"\bcharacters?\b",
        r"\bstring\b",
        r"\barray\b",
        r"\bmatrix\b",
        r"\bgraph\b",
        r"\btree\b",
        r"\bnode\b",
        r"\bvertex\b",
        r"\bedge\b",
        r"\b1e[0-9]+\b",
        r"\b10\^[0-9]+\b",
        r"\b[a-z]\s*≤\s*[a-z0-9]+\s*≤\s*[a-z0-9]+\b",
    ]

    for line in lines:
        lowered = line.lower()
        if any(re.search(pattern, lowered) for pattern in patterns):
            constraint_like.append(line)

    if not constraint_like:
        return ""

    constraint_like = constraint_like[:12]

    return (
        "Possible constraints and format hints extracted from the statement:\n- "
        + "\n- ".join(constraint_like)
    )


def _build_generation_prompt(prompt, language):
    language_name = _language_label(language)
    constraints_hint = _extract_possible_constraints_hint(prompt)

    extra_hint = ""
    if constraints_hint:
        extra_hint = "\n\n" + constraints_hint + "\n"

    return (
        "Generate both the input generator and the reference solution in %s.\n"
        "Use %s for all generated code unless explicitly stated otherwise in the task description.\n\n"
        "Important requirements for the input generator:\n"
        "1. It must strictly follow the input format from the task statement.\n"
        "2. It must respect all stated and implied constraints.\n"
        "3. It must not invent unrelated lines, values, sections, or tokens.\n"
        "4. It must generate valid and realistic examples, not nonsense data.\n"
        "5. If constraints are missing, infer conservative reasonable limits from the statement and keep inputs modest.\n"
        "6. Prefer natural and meaningful values whenever possible.\n"
        "7. If the task has a natural notion of positive vs negative examples, generate a healthy mix of both kinds.\n"
        "8. Include edge cases in the generator output distribution, not just typical random cases.\n"
        "9. Edge cases may include minimum size, maximum reasonable size, repeated characters, repeated values, sorted data, reverse-sorted data, all-equal values, single-element cases, empty-like boundary representations if valid, and specially structured tricky cases.\n"
        "10. If the task is about words or strings, prefer readable lowercase words or simple structured strings when possible instead of meaningless random character noise, unless the statement explicitly requires arbitrary strings.\n"
        "11. If the task is about checking a property, generate both cases where the property holds and cases where it does not hold.\n"
        "12. If the task is about palindromes, balance, validity, membership, ordering, equality, uniqueness, or feasibility, ensure the generator can produce both satisfying and non-satisfying examples.\n"
        "13. Do not generate absurdly large integers, giant arrays, or very long strings unless the statement clearly requires them.\n"
        "14. For strings, use only the alphabet and structure implied by the statement.\n"
        "15. For arrays, matrices, trees, or graphs, generate structures that match the exact required layout.\n"
        "16. The generator must be deterministic for a given seed, but different seeds should usually produce different valid inputs.\n"
        "17. The generator should have variety across seeds: some seeds should produce ordinary cases, some should produce edge cases, and some should produce tricky counterexamples.\n"
        "%s\n"
        "Problem description:\n"
        "%s"
    ) % (language_name, language_name, extra_hint, prompt)


class AddTaskHandler(SimpleHandler("add_task.html", permission_all=True)):
    @require_permission(BaseHandler.PERMISSION_ALL)
    def post(self):
        fallback_page = self.url("tasks", "add")

        try:
            attrs = dict()

            self.get_string(attrs, "name", empty=None)
            assert attrs.get("name") is not None, "No task name specified."
            attrs["title"] = attrs["name"]
            attrs["submission_format"] = ["%s.%%l" % attrs["name"]]

            task = Task(**attrs)
            self.sql_session.add(task)

        except Exception as error:
            self.service.add_notification(
                make_datetime(), "Invalid field(s)", repr(error))
            self.redirect(fallback_page)
            return

        try:
            attrs = dict()
            attrs["description"] = "Default"
            attrs["autojudge"] = True
            attrs["task_type"] = "Batch"
            attrs["task_type_parameters"] = ["alone", ["", ""], "diff"]
            attrs["score_type"] = "Sum"
            attrs["score_type_parameters"] = 100
            attrs["task"] = task
            dataset = Dataset(**attrs)
            self.sql_session.add(dataset)
            task.active_dataset = dataset

        except Exception as error:
            self.service.add_notification(
                make_datetime(), "Invalid field(s)", repr(error))
            self.redirect(fallback_page)
            return

        if self.try_commit():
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
        self.r_params["task_name"] = ""
        self.r_params["title"] = ""
        self.r_params["language"] = "c"
        self.r_params["ai_result"] = None
        self.r_params["generator_preview"] = ""
        self.r_params["generator_error"] = ""
        self.r_params["solution_preview"] = ""
        self.r_params["preview_rows"] = []
        self.r_params["num_examples"] = 3
        self.render("generate_task.html", **self.r_params)

    @require_permission(BaseHandler.PERMISSION_ALL)
    def post(self):
        prompt = self.get_argument("prompt", "").strip()
        task_name = self.get_argument("task_name", "").strip()
        title = self.get_argument("title", "").strip()
        language = _normalize_generation_language(self.get_argument("language", "c"))
        input_generator = self.get_argument("input_generator", "").strip()
        solution = self.get_argument("solution", "").strip()

        try:
            num_examples = int(self.get_argument("num_examples", "3"))
        except (TypeError, ValueError):
            num_examples = 3

        if num_examples < 1:
            num_examples = 1
        if num_examples > 10:
            num_examples = 10

        if not prompt:
            self.service.add_notification(
                make_datetime(),
                "Invalid input",
                "Please provide a problem description."
            )
            self.redirect(self.url("tasks", "generate"))
            return

        action = self.get_argument("action", "")

        if action == "play":
            generator_preview = ""
            solution_preview = ""
            generator_error = ""
            preview_rows = []

            if not input_generator:
                self.service.add_notification(
                    make_datetime(),
                    "Missing input generator",
                    "Please generate the input generator first."
                )
                self.redirect(self.url("tasks", "generate"))
                return

            if not solution:
                self.service.add_notification(
                    make_datetime(),
                    "Missing solution",
                    "Please generate the solution first."
                )
                self.redirect(self.url("tasks", "generate"))
                return

            run_result = run_generator_and_solution_multiple(
                input_generator,
                solution,
                num_examples,
                language,
            )

            if run_result["ok"]:
                preview_rows = run_result.get("preview_rows", [])
                if preview_rows:
                    generator_preview = preview_rows[0].get("input", "")
                    solution_preview = preview_rows[0].get("output", "")
            else:
                failed_part = run_result.get("failed_part", "unknown")
                stage = run_result.get("stage", "unknown")
                generator_error = "[%s - %s]\n%s" % (
                    failed_part,
                    stage,
                    run_result.get("output", "")
                )
                preview_rows = run_result.get("preview_rows", [])
                if preview_rows:
                    generator_preview = preview_rows[0].get("input", "")
                    solution_preview = preview_rows[0].get("output", "")

            self.r_params = self.render_params()
            self.r_params["prompt"] = prompt
            self.r_params["task_name"] = task_name
            self.r_params["title"] = title
            self.r_params["language"] = language
            self.r_params["generator_preview"] = generator_preview
            self.r_params["solution_preview"] = solution_preview
            self.r_params["generator_error"] = generator_error
            self.r_params["preview_rows"] = preview_rows
            self.r_params["num_examples"] = num_examples
            self.r_params["ai_result"] = {
                "tests": [],
                "input_generator": input_generator,
                "solution": solution,
                "meta": {
                    "language": language,
                },
                "raw": None,
                "show_outputs": False,
                "can_create_task": bool(input_generator or solution),
            }
            self.render("generate_task.html", **self.r_params)
            return

        if action == "create_task":
            title = title or task_name

            if not task_name:
                self.service.add_notification(
                    make_datetime(),
                    "Invalid task name",
                    "Please provide a name for the new task."
                )
                self.redirect(self.url("tasks", "generate"))
                return

            if self.sql_session.query(Task).filter(Task.name == task_name).first():
                self.service.add_notification(
                    make_datetime(),
                    "Task already exists",
                    "A task named '%s' already exists." % task_name
                )
                self.redirect(self.url("tasks", "generate"))
                return

            if not input_generator and not solution:
                self.service.add_notification(
                    make_datetime(),
                    "Missing generated code",
                    "Please generate input generator and solution first."
                )
                self.redirect(self.url("tasks", "generate"))
                return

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

            if input_generator:
                generator_pdf = text_to_pdf_bytes(
                    input_generator,
                    title="%s - Input Generator" % task_name,
                )
                generator_digest = self.service.file_cacher.put_file_content(
                    generator_pdf,
                    desc="%s input generator pdf" % task_name
                )
                generator_attachment = Attachment(
                    filename="input_generator.pdf",
                    digest=generator_digest,
                    task=task,
                )
                self.sql_session.add(generator_attachment)

            if solution:
                solution_pdf = text_to_pdf_bytes(
                    solution,
                    title="%s - Solution" % task_name,
                )
                solution_digest = self.service.file_cacher.put_file_content(
                    solution_pdf,
                    desc="%s solution pdf" % task_name
                )
                solution_attachment = Attachment(
                    filename="solution.pdf",
                    digest=solution_digest,
                    task=task,
                )
                self.sql_session.add(solution_attachment)

            if self.try_commit():
                self.service.proxy_service.reinitialize()
                self.redirect(self.url("task", task.id))
                return

            self.redirect(self.url("tasks", "generate"))
            return

        generation_prompt = _build_generation_prompt(prompt, language)

        try:
            result = cms_ai.generate_from_prompt(
                generation_prompt,
                mode="generator_and_solution",
            )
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
        self.r_params["task_name"] = task_name
        self.r_params["title"] = title
        self.r_params["language"] = language
        self.r_params["generator_preview"] = ""
        self.r_params["generator_error"] = ""
        self.r_params["solution_preview"] = ""
        self.r_params["preview_rows"] = []
        self.r_params["num_examples"] = num_examples
        self.r_params["ai_result"] = {
            "tests": [],
            "input_generator": result.get("input_generator", ""),
            "solution": result.get("solution", ""),
            "meta": result.get("meta", {}),
            "raw": result,
            "show_outputs": False,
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
