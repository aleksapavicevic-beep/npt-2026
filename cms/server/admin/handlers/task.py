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

import json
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
from cms.ai_grading import (
    AI_GRADING_RULES_FILENAME,
    extract_task_statement_text,
    infer_task_ai_grading_payload_from_statement,
    load_task_ai_grading_payload,
    normalize_ai_grading_payload,
)
from cms.db import Attachment, Contest, Dataset, Session, Statement, Submission, Task, Testcase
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


def _generated_statement_language():
    return "en"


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


def _build_generation_context(prompt, language):
    language_name = _language_label(language)
    constraints_hint = _extract_possible_constraints_hint(prompt)

    parts = [
        f"Preferred implementation language: {language_name}.",
    ]

    if constraints_hint:
        parts.append(constraints_hint)

    parts.extend(
        [
            "Problem description:",
            prompt,
        ]
    )
    return "\n\n".join(parts)


def _build_solution_generation_prompt(prompt, language):
    return "\n\n".join(
        [
            _build_generation_context(prompt, language),
            "Task: Write the complete reference solution for this programming problem.",
            "Requirements:",
            "- Return only the complete source file.",
            "- The program must be correct and compilable.",
            "- Prefer a clear, straightforward, beginner-friendly implementation.",
        ]
    )


def _build_input_generator_prompt(prompt, language, solution):
    return "\n\n".join(
        [
            _build_generation_context(prompt, language),
            "Reference solution for alignment:",
            solution,
            "Task: Write a complete input generator for this problem.",
            "Requirements:",
            "- Return only the complete source file.",
            "- Output exactly one valid test case per run.",
            "- Strictly follow the problem input format and constraints.",
            "- Different seeds should usually produce different valid inputs.",
            "- Read the seed from argv[1] if available; otherwise from environment variable CMS_GENERATION_SEED if available; otherwise fall back to current time.",
            "- Generate varied but realistic valid inputs, including edge cases across different seeds.",
            "- If constraints are missing or ambiguous, prefer conservative, preview-safe limits.",
            "- Ensure the provided reference solution can process generated inputs quickly and print the result comfortably during preview.",
            "- Avoid pathological inputs that would cause enormous integers, extremely long outputs, excessive memory usage, excessive runtime, or recursion-depth problems unless the statement explicitly requires them.",
            "- For tasks involving Fibonacci, factorials, exponentiation, combinatorics, counting DP, or any sequence whose values grow very quickly, keep generated parameters small unless explicit constraints justify larger values.",
        ]
    )


def _build_input_generator_repair_prompt(
    prompt,
    language,
    solution,
    previous_generator,
    failure_output,
):
    return "\n\n".join(
        [
            _build_generation_context(prompt, language),
            "Reference solution for alignment:",
            solution,
            "Previous generator that needs revision:",
            previous_generator,
            "Observed preview failure:",
            failure_output or "The generator did not consistently produce preview-safe valid test cases.",
            "Task: Rewrite the entire input generator so it keeps the same input format but produces varied, valid, preview-safe cases.",
            "Requirements:",
            "- Return only the complete source file.",
            "- Output exactly one valid test case per run.",
            "- Preserve the required input format.",
            "- Keep edge cases and variation, but tighten ranges or structure when needed so the reference solution runs comfortably during preview.",
            "- If the task has fast-growing values or outputs, prefer small conservative parameters unless the statement explicitly requires large ones.",
            "- Read the seed from argv[1] if available; otherwise from environment variable CMS_GENERATION_SEED if available; otherwise fall back to current time.",
            "- Make different seeds usually produce different valid inputs.",
        ]
    )


def _preview_failure_looks_generator_related(run_result):
    failed_part = run_result.get("failed_part", "")
    stage = run_result.get("stage", "")
    output = (run_result.get("output", "") or "").lower()

    if failed_part == "generator":
        return True

    if failed_part == "solution" and stage == "run":
        markers = (
            "timed out",
            "exceeds the limit",
            "int string conversion",
            "maximum recursion depth exceeded",
            "memoryerror",
            "out of memory",
            "overflowerror",
        )
        return any(marker in output for marker in markers)

    return False


def _read_preview_rows_from_request(handler):
    inputs = handler.get_arguments("preview_input")
    outputs = handler.get_arguments("preview_output")
    seeds = handler.get_arguments("preview_seed")

    rows = []
    rows_count = max(len(inputs), len(outputs), len(seeds))
    for index in range(rows_count):
        input_text = inputs[index] if index < len(inputs) else ""
        output_text = outputs[index] if index < len(outputs) else ""
        seed = seeds[index] if index < len(seeds) else ""

        if not input_text and not output_text:
            continue

        rows.append(
            {
                "input": input_text,
                "output": output_text,
                "seed": seed,
            }
        )

    return rows


def _store_generated_testcases(handler, task, dataset, preview_rows):
    existing_codenames = set(dataset.testcases.keys())
    next_index = 1
    saved_count = 0
    for row in preview_rows:
        input_text = row.get("input", "")
        output_text = row.get("output", "")
        if input_text == "" and output_text == "":
            continue

        while True:
            codename = "generated_%03d" % next_index
            next_index += 1
            if codename not in existing_codenames:
                existing_codenames.add(codename)
                break

        input_digest = handler.service.file_cacher.put_file_content(
            input_text.encode("utf-8"),
            "Generated testcase input %s for task %s" % (codename, task.name),
        )
        output_digest = handler.service.file_cacher.put_file_content(
            output_text.encode("utf-8"),
            "Generated testcase output %s for task %s" % (codename, task.name),
        )
        handler.sql_session.add(
            Testcase(
                codename=codename,
                public=False,
                input=input_digest,
                output=output_digest,
                dataset=dataset,
            )
        )
        saved_count += 1

    return saved_count


def _generate_ai_testcases_from_statement(handler, task, num_examples=3, language="c"):
    prompt = extract_task_statement_text(task, handler.service.file_cacher)
    if not prompt:
        raise ValueError("No readable statement text was found for this task.")

    language = _normalize_generation_language(language)

    solution_result = cms_ai.generate_code_from_prompt(
        _build_solution_generation_prompt(prompt, language),
        "solution",
    )
    solution_code = solution_result.get("solution", "")
    if not solution_code.strip():
        raise cms_ai.AIError("AI response did not contain a valid solution.")

    generator_result = cms_ai.generate_code_from_prompt(
        _build_input_generator_prompt(
            prompt,
            language,
            solution_code,
        ),
        "input_generator",
    )
    generator_code = generator_result.get("input_generator", "")
    if not generator_code.strip():
        raise cms_ai.AIError("AI response did not contain a valid input generator.")

    for _ in range(2):
        preview_check = run_generator_and_solution_multiple(
            generator_code,
            solution_code,
            1,
            language,
        )
        if preview_check["ok"]:
            break

        if not _preview_failure_looks_generator_related(preview_check):
            break

        repaired_generator_result = cms_ai.generate_code_from_prompt(
            _build_input_generator_repair_prompt(
                prompt,
                language,
                solution_code,
                generator_code,
                preview_check.get("output", ""),
            ),
            "input_generator",
        )
        repaired_generator_code = repaired_generator_result.get("input_generator", "")
        if not repaired_generator_code.strip():
            break

        if repaired_generator_code.strip() == generator_code.strip():
            break

        generator_result = repaired_generator_result
        generator_code = repaired_generator_code

    run_result = run_generator_and_solution_multiple(
        generator_code,
        solution_code,
        num_examples,
        language,
    )

    preview_rows = run_result.get("preview_rows", [])
    if not run_result["ok"] and len(preview_rows) == 0:
        raise cms_ai.AIError(
            run_result.get(
                "output",
                "Could not generate preview testcases from the task statement.",
            )
        )

    return preview_rows


def _empty_ai_grading_rule_form() -> dict:
    return {
        "name": "",
        "requirement": "",
        "penalty_multiplier": "",
        "languages": "",
    }


def _empty_ai_grading_form() -> dict:
    return {
        "enabled": False,
        "hide_summary_from_students": False,
        "problem_context": "",
        "combine_penalties": "product",
        "rules": [_empty_ai_grading_rule_form()],
        "has_saved_config": False,
    }


def _payload_to_ai_grading_form(payload: dict | None) -> dict:
    if payload is None:
        return _empty_ai_grading_form()

    rules = [
        {
            "name": str(rule.get("name", "")).strip(),
            "requirement": str(rule.get("requirement", "")).strip(),
            "penalty_multiplier": (
                ""
                if rule.get("penalty_multiplier") in (None, "")
                else str(rule.get("penalty_multiplier"))
            ),
            "languages": ", ".join(rule.get("languages", [])),
        }
        for rule in payload.get("rules", [])
    ]

    return {
        "enabled": bool(payload.get("enabled", True)),
        "hide_summary_from_students": not bool(
            payload.get("show_summary_to_students", True)
        ),
        "problem_context": str(payload.get("problem_context", "")).strip(),
        "combine_penalties": str(payload.get("combine_penalties", "product")).strip().lower(),
        "rules": rules or [_empty_ai_grading_rule_form()],
        "has_saved_config": True,
    }


def _read_ai_grading_form_from_request(handler: BaseHandler) -> dict:
    names = handler.get_arguments("ai_rule_name")
    requirements = handler.get_arguments("ai_rule_requirement")
    penalty_multipliers = handler.get_arguments("ai_rule_penalty_multiplier")
    languages = handler.get_arguments("ai_rule_languages")

    rules_count = max(
        len(names),
        len(requirements),
        len(penalty_multipliers),
        len(languages),
        1,
    )

    rules = []
    for index in range(rules_count):
        rules.append(
            {
                "name": names[index].strip() if index < len(names) else "",
                "requirement": (
                    requirements[index].strip() if index < len(requirements) else ""
                ),
                "penalty_multiplier": (
                    penalty_multipliers[index].strip()
                    if index < len(penalty_multipliers)
                    else ""
                ),
                "languages": languages[index].strip() if index < len(languages) else "",
            }
        )

    return {
        "enabled": "enabled" in handler.request.arguments,
        "hide_summary_from_students": (
            "hide_summary_from_students" in handler.request.arguments
        ),
        "problem_context": handler.get_argument("problem_context", "").strip(),
        "combine_penalties": (
            handler.get_argument("combine_penalties", "product").strip().lower()
            or "product"
        ),
        "rules": rules,
        "has_saved_config": False,
    }


def _payload_from_ai_grading_form(form: dict) -> dict:
    payload = {
        "enabled": bool(form.get("enabled", False)),
        "show_summary_to_students": not bool(
            form.get("hide_summary_from_students", False)
        ),
        "problem_context": str(form.get("problem_context", "")).strip(),
        "combine_penalties": str(form.get("combine_penalties", "product")).strip().lower(),
        "rules": [],
    }

    for index, rule in enumerate(form.get("rules", []), start=1):
        name = str(rule.get("name", "")).strip()
        requirement = str(rule.get("requirement", "")).strip()
        penalty_text = str(rule.get("penalty_multiplier", "")).strip()
        languages_text = str(rule.get("languages", "")).strip()

        if not any((name, requirement, penalty_text, languages_text)):
            continue

        if not requirement:
            raise ValueError(f"AI grading rule #{index} must define a requirement.")

        try:
            penalty_multiplier = 0.5 if penalty_text == "" else float(penalty_text)
        except ValueError as error:
            raise ValueError(
                f"AI grading rule #{index} has an invalid penalty multiplier."
            ) from error

        if not 0.0 <= penalty_multiplier <= 1.0:
            raise ValueError(
                f"AI grading rule #{index} must use a penalty multiplier between 0 and 1."
            )

        languages = [language.strip() for language in languages_text.split(",") if language.strip()]
        rule_payload = {
            "name": name or f"Rule {index}",
            "requirement": requirement,
            "penalty_multiplier": penalty_multiplier,
        }
        if languages:
            rule_payload["languages"] = languages
        payload["rules"].append(rule_payload)

    return normalize_ai_grading_payload(
        payload, allow_empty_rules=not payload["enabled"]
    )


def _is_empty_ai_grading_payload(payload: dict) -> bool:
    return (
        not payload.get("enabled", False)
        and bool(payload.get("show_summary_to_students", True))
        and str(payload.get("problem_context", "")).strip() == ""
        and str(payload.get("combine_penalties", "product")).strip().lower() == "product"
        and len(payload.get("rules", [])) == 0
    )


def _render_task_page(
    handler: BaseHandler,
    task: Task,
    *,
    ai_grading_form: dict | None = None,
    ai_grading_error: str | None = None,
):
    handler.contest = task.contest

    if ai_grading_form is None:
        try:
            ai_grading_form = _payload_to_ai_grading_form(
                load_task_ai_grading_payload(task, handler.service.file_cacher)
            )
        except Exception as error:
            ai_grading_form = _empty_ai_grading_form()
            ai_grading_error = str(error)

    handler.r_params = handler.render_params()
    handler.r_params["task"] = task
    handler.r_params["primary_statements"] = task.primary_statements
    handler.r_params["ai_grading_rules_filename"] = AI_GRADING_RULES_FILENAME
    handler.r_params["ai_grading_form"] = ai_grading_form
    handler.r_params["ai_grading_error"] = ai_grading_error
    handler.r_params["submissions"] = \
        handler.sql_session.query(Submission)\
            .join(Task).filter(Task.id == task.id)\
            .order_by(Submission.timestamp.desc()).all()
    handler.render("task.html", **handler.r_params)


class AddTaskHandler(BaseHandler):
    def _manageable_contests(self):
        query = self.sql_session.query(Contest).order_by(Contest.name)
        if self.is_professor():
            query = query.filter(Contest.admin_id == self.current_user.id)
        return query.all()

    @staticmethod
    def _next_task_num(contest: Contest) -> int:
        nums = [task.num for task in contest.tasks if task.num is not None]
        return max(nums) + 1 if nums else 0

    @require_permission("all,professor")
    def get(self):
        self.r_params = self.render_params()
        self.r_params["contests"] = self._manageable_contests()
        self.render("add_task.html", **self.r_params)

    @require_permission("all,professor")
    def post(self):
        fallback_page = self.url("tasks", "add")

        try:
            attrs = dict()

            self.get_string(attrs, "name", empty=None)
            assert attrs.get("name") is not None, "No task name specified."
            attrs["title"] = attrs["name"]
            attrs["submission_format"] = ["%s.%%l" % attrs["name"]]

            task = Task(**attrs)

            contests = self._manageable_contests()
            contest = None
            contest_id = self.get_argument("contest_id", "")
            if contest_id:
                contest = self.safe_get_item(Contest, contest_id)
                if not self.can_manage_contest(contest):
                    raise tornado.web.HTTPError(403)
            elif len(contests) == 1:
                contest = contests[0]

            if self.is_professor() and contest is None:
                self.service.add_notification(
                    make_datetime(),
                    "Invalid task",
                    "No contest assigned to this professor.",
                )
                self.redirect(self.url("tasks", "generate"))
                return

            if contest is not None:
                task.contest = contest
                task.num = self._next_task_num(contest)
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


class GenerateTaskFromTextHandler(SimpleHandler("generate_task.html")):
    """Generate a task definition from a natural language description."""

    @require_permission("all,professor")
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

    @require_permission("all,professor")
    def post(self):
        prompt = self.get_argument("prompt", "").strip()
        task_name = self.get_argument("task_name", "").strip()
        title = self.get_argument("title", "").strip()
        language = _normalize_generation_language(self.get_argument("language", "c"))
        input_generator = self.get_argument("input_generator", "").strip()
        solution = self.get_argument("solution", "").strip()
        preview_rows_from_request = _read_preview_rows_from_request(self)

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

            preview_rows = preview_rows_from_request
            if not preview_rows and input_generator and solution:
                run_result = run_generator_and_solution_multiple(
                    input_generator,
                    solution,
                    num_examples,
                    language,
                )
                preview_rows = run_result.get("preview_rows", [])
                if not run_result["ok"] and len(preview_rows) == 0:
                    self.service.add_notification(
                        make_datetime(),
                        "Generated testcase creation failed",
                        run_result.get("output", "Could not generate preview testcases."),
                    )
                    self.r_params = self.render_params()
                    self.r_params["prompt"] = prompt
                    self.r_params["task_name"] = task_name
                    self.r_params["title"] = title
                    self.r_params["language"] = language
                    self.r_params["generator_preview"] = ""
                    self.r_params["solution_preview"] = ""
                    self.r_params["generator_error"] = run_result.get("output", "")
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
                        "can_create_task": True,
                    }
                    self.render("generate_task.html", **self.r_params)
                    return

            task = Task(name=task_name, title=title)
            task.submission_format = ["%s.%%l" % task_name]
            if self.is_professor():
                contest = self.sql_session.query(Contest)\
                    .filter(Contest.admin_id == self.current_user.id)\
                    .order_by(Contest.name)\
                    .first()
                if contest is None:
                    raise ValueError("No contest assigned to this professor")
                task.contest = contest
                task.num = len(contest.tasks)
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

            statement_language = _generated_statement_language()
            statement_pdf = text_to_pdf_bytes(
                prompt,
                title="%s - Statement" % title,
            )
            statement_digest = self.service.file_cacher.put_file_content(
                statement_pdf,
                "Statement for task %s (lang: %s)" % (task_name, statement_language),
            )
            self.sql_session.add(
                Statement(statement_language, statement_digest, task=task)
            )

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

            saved_testcases = _store_generated_testcases(
                self,
                task,
                dataset,
                preview_rows,
            )

            if self.try_commit():
                self.service.proxy_service.reinitialize()
                if saved_testcases < num_examples:
                    self.service.add_notification(
                        make_datetime(),
                        "Task created with partial generated testcases",
                        "Saved %d generated testcase(s)." % saved_testcases,
                    )
                self.redirect(self.url("task", task.id))
                return

            self.redirect(self.url("tasks", "generate"))
            return

        try:
            solution_result = cms_ai.generate_code_from_prompt(
                _build_solution_generation_prompt(prompt, language),
                "solution",
            )
            generator_result = cms_ai.generate_code_from_prompt(
                _build_input_generator_prompt(
                    prompt,
                    language,
                    solution_result.get("solution", ""),
                ),
                "input_generator",
            )
        except cms_ai.AIError as error:
            self.service.add_notification(
                make_datetime(),
                "AI generation failed",
                str(error)
            )
            self.redirect(self.url("tasks", "generate"))
            return

        solution_code = solution_result.get("solution", "")
        generator_code = generator_result.get("input_generator", "")

        for _ in range(2):
            if not solution_code or not generator_code:
                break

            preview_check = run_generator_and_solution_multiple(
                generator_code,
                solution_code,
                1,
                language,
            )
            if preview_check["ok"]:
                break

            if not _preview_failure_looks_generator_related(preview_check):
                break

            try:
                repaired_generator_result = cms_ai.generate_code_from_prompt(
                    _build_input_generator_repair_prompt(
                        prompt,
                        language,
                        solution_code,
                        generator_code,
                        preview_check.get("output", ""),
                    ),
                    "input_generator",
                )
            except cms_ai.AIError:
                break

            repaired_generator_code = repaired_generator_result.get("input_generator", "")
            if not repaired_generator_code.strip():
                break

            if repaired_generator_code.strip() == generator_code.strip():
                break

            generator_result = repaired_generator_result
            generator_code = repaired_generator_code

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
            "input_generator": generator_code,
            "solution": solution_code,
            "meta": solution_result.get("meta", {}) or generator_result.get("meta", {}),
            "raw": json.dumps(
                {
                    "solution_meta": solution_result.get("meta", {}),
                    "generator_meta": generator_result.get("meta", {}),
                },
                indent=2,
                ensure_ascii=False,
            ),
            "show_outputs": False,
            "can_create_task": True,
        }
        self.render("generate_task.html", **self.r_params)


class TaskHandler(BaseHandler):
    """Task handler, with a POST method to edit the task."""

    @require_permission(BaseHandler.AUTHENTICATED)
    def get(self, task_id):
        task = self.safe_get_item(Task, task_id)
        if not self.can_view_task(task):
            raise tornado.web.HTTPError(403, "Admin is not authorized to view this task")
        _render_task_page(self, task)

    @require_permission("all,professor")
    def post(self, task_id):
        task = self.safe_get_item(Task, task_id)
        if not self.can_manage_task(task):
            raise tornado.web.HTTPError(403, "Admin is not authorized to manage this task")
        ai_grading_action = self.get_argument("ai_grading_action", "").strip()

        if ai_grading_action == "Generate from statement":
            current_ai_form = _read_ai_grading_form_from_request(self)
            try:
                payload = infer_task_ai_grading_payload_from_statement(
                    task, self.service.file_cacher
                )
            except Exception as error:
                self.service.add_notification(
                    make_datetime(),
                    "AI grading generation failed",
                    str(error),
                )
                _render_task_page(self, task, ai_grading_form=current_ai_form)
                return

            if payload is None:
                self.service.add_notification(
                    make_datetime(),
                    "AI grading generation failed",
                    "No explicit AI grading rules could be inferred from the task statement.",
                )
                _render_task_page(self, task, ai_grading_form=current_ai_form)
                return

            generated_form = _payload_to_ai_grading_form(payload)
            generated_form["enabled"] = current_ai_form["enabled"] or generated_form["enabled"]
            _render_task_page(self, task, ai_grading_form=generated_form)
            return

        try:
            previous_ai_payload = load_task_ai_grading_payload(
                task, self.service.file_cacher
            )
            force_ai_invalidation = False
        except Exception:
            previous_ai_payload = None
            force_ai_invalidation = AI_GRADING_RULES_FILENAME in task.attachments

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

        ai_grading_form = _read_ai_grading_form_from_request(self)
        try:
            ai_grading_payload = _payload_from_ai_grading_form(ai_grading_form)
        except Exception as error:
            self.service.add_notification(
                make_datetime(), "Invalid AI grading configuration", str(error))
            _render_task_page(
                self,
                task,
                ai_grading_form=ai_grading_form,
                ai_grading_error=str(error),
            )
            return

        ai_grading_attachment = task.attachments.get(AI_GRADING_RULES_FILENAME)
        ai_grading_payload_changed = force_ai_invalidation
        if _is_empty_ai_grading_payload(ai_grading_payload):
            if ai_grading_attachment is not None:
                self.sql_session.delete(ai_grading_attachment)
                ai_grading_payload_changed = True
        elif force_ai_invalidation or previous_ai_payload != ai_grading_payload:
            try:
                digest = self.service.file_cacher.put_file_content(
                    (json.dumps(ai_grading_payload, indent=2, sort_keys=True) + "\n").encode("utf-8"),
                    "AI grading rules for %s" % task.name,
                )
            except Exception as error:
                self.service.add_notification(
                    make_datetime(), "AI grading storage failed", repr(error))
                _render_task_page(self, task, ai_grading_form=ai_grading_form)
                return

            if ai_grading_attachment is None:
                self.sql_session.add(
                    Attachment(
                        filename=AI_GRADING_RULES_FILENAME,
                        digest=digest,
                        task=task,
                    )
                )
            else:
                ai_grading_attachment.digest = digest
            ai_grading_payload_changed = True

        if self.try_commit():
            if ai_grading_payload_changed:
                self.service.scoring_service.invalidate_submission(task_id=task_id)
            self.service.proxy_service.dataset_updated(
                task_id=task.id)
        self.redirect(self.url("task", task_id))


class GenerateDatasetAITestcasesHandler(BaseHandler):
    """Generate testcase examples for an existing dataset from the task statement."""

    @require_permission("all,professor")
    def get(self, dataset_id):
        dataset = self.safe_get_item(Dataset, dataset_id)
        task = dataset.task
        if not self.can_manage_task(task):
            raise tornado.web.HTTPError(403, "Admin is not authorized to manage this task")

        try:
            preview_rows = _generate_ai_testcases_from_statement(self, task)
        except ValueError as error:
            self.service.add_notification(
                make_datetime(),
                "AI testcase generation failed",
                str(error),
            )
            self.redirect(self.url("task", task.id))
            return
        except cms_ai.AIError as error:
            self.service.add_notification(
                make_datetime(),
                "AI testcase generation failed",
                str(error),
            )
            self.redirect(self.url("task", task.id))
            return
        except Exception as error:
            logger.exception(
                "Unexpected AI testcase generation failure for task %s",
                getattr(task, "name", "<unknown>"),
            )
            self.service.add_notification(
                make_datetime(),
                "AI testcase generation failed",
                str(error),
            )
            self.redirect(self.url("task", task.id))
            return

        saved_testcases = _store_generated_testcases(
            self,
            task,
            dataset,
            preview_rows,
        )

        if saved_testcases == 0:
            self.service.add_notification(
                make_datetime(),
                "AI testcase generation failed",
                "AI generation finished, but no testcase could be saved.",
            )
            self.redirect(self.url("task", task.id))
            return

        if self.try_commit():
            self.service.proxy_service.dataset_updated(task_id=task.id)
            self.service.add_notification(
                make_datetime(),
                "AI testcase generation completed",
                "Saved %d generated testcase(s) to dataset '%s'."
                % (saved_testcases, dataset.description),
            )

        self.redirect(self.url("task", task.id))


class AddStatementHandler(BaseHandler):
    """Add a statement to a task."""

    @require_permission("all,professor")
    def get(self, task_id):
        task = self.safe_get_item(Task, task_id)
        if not self.can_manage_task(task):
            raise tornado.web.HTTPError(403, "Admin is not authorized to manage this task")
        self.contest = task.contest

        self.r_params = self.render_params()
        self.r_params["task"] = task
        self.render("add_statement.html", **self.r_params)

    @require_permission("all,professor")
    def post(self, task_id):
        fallback_page = self.url("task", task_id, "statements", "add")

        task = self.safe_get_item(Task, task_id)
        if not self.can_manage_task(task):
            raise tornado.web.HTTPError(403, "Admin is not authorized to manage this task")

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

    @require_permission("all,professor")
    def delete(self, task_id, statement_id):
        statement = self.safe_get_item(Statement, statement_id)
        task = self.safe_get_item(Task, task_id)
        if not self.can_manage_task(task):
            raise tornado.web.HTTPError(403, "Admin is not authorized to manage this task")

        if task is not statement.task:
            raise tornado.web.HTTPError(404)

        self.sql_session.delete(statement)
        if self.try_commit():
            self.service.scoring_service.invalidate_submission(task_id=task.id)

        self.write("%s" % task.id)


class AddAttachmentHandler(BaseHandler):
    """Add an attachment to a task."""

    @require_permission("all,professor")
    def get(self, task_id):
        task = self.safe_get_item(Task, task_id)
        if not self.can_manage_task(task):
            raise tornado.web.HTTPError(403, "Admin is not authorized to manage this task")
        self.contest = task.contest

        self.r_params = self.render_params()
        self.r_params["task"] = task
        self.r_params["ai_grading_rules_filename"] = AI_GRADING_RULES_FILENAME
        self.render("add_attachment.html", **self.r_params)

    @require_permission("all,professor")
    def post(self, task_id):
        fallback_page = self.url("task", task_id, "attachments", "add")

        task = self.safe_get_item(Task, task_id)
        if not self.can_manage_task(task):
            raise tornado.web.HTTPError(403, "Admin is not authorized to manage this task")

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

    @require_permission("all,professor")
    def delete(self, task_id, attachment_id):
        attachment = self.safe_get_item(Attachment, attachment_id)
        task = self.safe_get_item(Task, task_id)
        if not self.can_manage_task(task):
            raise tornado.web.HTTPError(403, "Admin is not authorized to manage this task")

        if attachment.task is not task:
            raise tornado.web.HTTPError(404)

        should_invalidate_scores = attachment.filename == AI_GRADING_RULES_FILENAME
        self.sql_session.delete(attachment)
        if self.try_commit() and should_invalidate_scores:
            self.service.scoring_service.invalidate_submission(task_id=task.id)

        self.write("%s" % task.id)


class AddDatasetHandler(BaseHandler):
    """Add a new, clean dataset to a task."""

    @require_permission("all,professor")
    def get(self, task_id):
        task = self.safe_get_item(Task, task_id)
        if not self.can_manage_task(task):
            raise tornado.web.HTTPError(403, "Admin is not authorized to manage this task")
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

    @require_permission("all,professor")
    def post(self, task_id):
        fallback_page = self.url("task", task_id, "add_dataset")

        task = self.safe_get_item(Task, task_id)
        if not self.can_manage_task(task):
            raise tornado.web.HTTPError(403, "Admin is not authorized to manage this task")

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

    @require_permission("all,professor")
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

    @require_permission("all,professor")
    def get(self, task_id):
        task = self.safe_get_item(Task, task_id)
        if not self.can_manage_task(task):
            raise tornado.web.HTTPError(403, "Admin is not authorized to manage this task")
        submission_query = self.sql_session.query(Submission)\
            .filter(Submission.task == task)

        self.render_params_for_remove_confirmation(submission_query)
        self.r_params["task"] = task
        self.render("task_remove.html", **self.r_params)

    @require_permission("all,professor")
    def delete(self, task_id):
        task = self.safe_get_item(Task, task_id)
        if not self.can_manage_task(task):
            raise tornado.web.HTTPError(403, "Admin is not authorized to manage this task")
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
