#!/usr/bin/env python3

"""Tests for AI-based submission requirement grading."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from cms import ai_grading as cms_ai_grading


class TestAIGradingHelpers(unittest.TestCase):
    def test_infer_rules_from_statement_text_detects_required_recursion(self):
        rules = cms_ai_grading._infer_rules_from_statement_text(
            "Calculate factorial of n. You must use recursion for this task."
        )

        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0].name, "Use recursion")
        self.assertEqual(rules[0].penalty_multiplier, 0.5)

    def test_infer_rules_from_statement_text_detects_required_recursion_in_local_language(self):
        rules = cms_ai_grading._infer_rules_from_statement_text(
            "Izracunati faktorijel broja n. Zadatak rijesiti rekurzivno."
        )

        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0].name, "Use recursion")
        self.assertEqual(rules[0].penalty_multiplier, 0.5)

    def test_infer_rules_from_statement_text_detects_recursive_requirement_with_iterative_penalty(self):
        rules = cms_ai_grading._infer_rules_from_statement_text(
            "Potrebno je naci n-ti fibonacijev broj. Za maksimalan broj bodova "
            "zadatak mora biti rijesen rekurzivno. Za iterativno resenje dobija "
            "se 30% bodova manje od ukupnog broja bodova."
        )

        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0].name, "Use recursion")
        self.assertEqual(rules[0].penalty_multiplier, 0.7)

    def test_load_task_ai_grading_config_parses_rules_attachment(self):
        file_cacher = Mock()
        file_cacher.get_file_content.return_value = b"""
        {
          "problem_context": "Factorial of n. Use recursion.",
          "combine_penalties": "minimum",
          "rules": [
            {
              "name": "Use recursion",
              "requirement": "The solution must use recursion.",
              "penalty_multiplier": 0.5
            }
          ]
        }
        """

        task = SimpleNamespace(
            attachments={
                cms_ai_grading.AI_GRADING_RULES_FILENAME: SimpleNamespace(
                    digest="rules-digest"
                )
            }
        )

        config = cms_ai_grading.load_task_ai_grading_config(task, file_cacher)

        self.assertEqual(config.problem_context, "Factorial of n. Use recursion.")
        self.assertEqual(config.combine_penalties, "minimum")
        self.assertEqual(len(config.rules), 1)
        self.assertEqual(config.rules[0].name, "Use recursion")
        self.assertEqual(config.rules[0].penalty_multiplier, 0.5)

    def test_load_task_ai_grading_payload_preserves_disabled_manual_config(self):
        file_cacher = Mock()
        file_cacher.get_file_content.return_value = b"""
        {
          "enabled": false,
          "problem_context": "Professor supplied context.",
          "combine_penalties": "product",
          "rules": []
        }
        """

        task = SimpleNamespace(
            attachments={
                cms_ai_grading.AI_GRADING_RULES_FILENAME: SimpleNamespace(
                    digest="rules-digest"
                )
            }
        )

        payload = cms_ai_grading.load_task_ai_grading_payload(task, file_cacher)

        self.assertIsNotNone(payload)
        self.assertFalse(payload["enabled"])
        self.assertEqual(payload["problem_context"], "Professor supplied context.")
        self.assertEqual(payload["combine_penalties"], "product")
        self.assertEqual(payload["rules"], [])

    def test_show_ai_grading_summary_to_students_defaults_true_without_config(self):
        task = SimpleNamespace(attachments={})

        self.assertTrue(
            cms_ai_grading.show_ai_grading_summary_to_students(task, Mock())
        )

    @patch("cms.ai_grading._extract_pdf_text")
    @patch("cms.ai_grading._request_json_from_model")
    @patch.dict("os.environ", {"OPENAI_API_KEY": "env-key"}, clear=True)
    def test_infer_task_ai_grading_payload_from_statement_returns_canonical_payload(
        self, mock_request_json_from_model, mock_extract_pdf_text
    ):
        mock_extract_pdf_text.return_value = (
            "Compute factorial of n. The solution must use recursion."
        )
        mock_request_json_from_model.return_value = {
            "problem_context": "Compute factorial of n.",
            "combine_penalties": "minimum",
            "rules": [
                {
                    "name": "Use recursion",
                    "requirement": "The contestant must solve the task using recursion.",
                    "penalty_multiplier": 0.5,
                    "languages": ["Python 3 / CPython"],
                }
            ],
        }

        file_cacher = Mock()
        file_cacher.get_file_content.return_value = b"%PDF fake"
        task = SimpleNamespace(
            name="factorial",
            title="Factorial",
            attachments={},
            statements={"en": SimpleNamespace(digest="statement-digest")},
        )

        with patch.object(
            cms_ai_grading.config,
            "ai",
            SimpleNamespace(
                enabled=True,
                provider="openai",
                endpoint=None,
                api_key=None,
                model="gpt-4o-mini",
                timeout=12.0,
            ),
        ):
            payload = cms_ai_grading.infer_task_ai_grading_payload_from_statement(
                task, file_cacher
            )

        self.assertIsNotNone(payload)
        self.assertTrue(payload["enabled"])
        self.assertEqual(payload["problem_context"], "Compute factorial of n.")
        self.assertEqual(payload["combine_penalties"], "minimum")
        self.assertEqual(len(payload["rules"]), 1)
        self.assertEqual(payload["rules"][0]["languages"], ["Python 3 / CPython"])
        mock_request_json_from_model.assert_called_once()

    @patch("cms.ai_grading._extract_pdf_text")
    @patch("cms.ai_grading._request_json_from_model")
    @patch.dict("os.environ", {"OPENAI_API_KEY": "env-key"}, clear=True)
    def test_load_task_ai_grading_config_infers_rules_from_statement_with_llm(
        self, mock_request_json_from_model, mock_extract_pdf_text
    ):
        mock_extract_pdf_text.return_value = (
            "Compute factorial of n. The solution must use recursion."
        )
        mock_request_json_from_model.return_value = {
            "problem_context": "Compute factorial of n.",
            "combine_penalties": "product",
            "rules": [
                {
                    "name": "Use recursion",
                    "requirement": "The contestant must solve the task using recursion.",
                    "penalty_multiplier": 0.5,
                }
            ],
        }

        file_cacher = Mock()
        file_cacher.get_file_content.return_value = b"%PDF fake"
        task = SimpleNamespace(
            name="factorial",
            title="Factorial",
            attachments={},
            statements={"en": SimpleNamespace(digest="statement-digest")},
        )

        with patch.object(
            cms_ai_grading.config,
            "ai",
            SimpleNamespace(
                enabled=True,
                provider="openai",
                endpoint=None,
                api_key=None,
                model="gpt-4o-mini",
                timeout=12.0,
            ),
        ):
            config = cms_ai_grading.load_task_ai_grading_config(task, file_cacher)

        self.assertIsNotNone(config)
        self.assertEqual(config.problem_context, "Compute factorial of n.")
        self.assertEqual(config.combine_penalties, "product")
        self.assertEqual(len(config.rules), 1)
        self.assertEqual(config.rules[0].name, "Use recursion")
        mock_request_json_from_model.assert_called_once()

    @patch.dict("os.environ", {}, clear=True)
    @patch("cms.ai_grading.requests.post")
    def test_apply_ai_grading_to_scores_uses_local_heuristic_for_recursion_rules(
        self, mock_post
    ):
        task = SimpleNamespace(
            name="factorial",
            title="Factorial",
            attachments={
                cms_ai_grading.AI_GRADING_RULES_FILENAME: SimpleNamespace(
                    digest="rules-digest"
                )
            },
        )
        submission = SimpleNamespace(
            id=123,
            language="Python 3 / CPython",
            files={"factorial.py": SimpleNamespace(digest="source-digest")},
        )

        file_cacher = Mock()
        file_cacher.get_file_content.side_effect = lambda digest: {
            "rules-digest": (
                b'{"rules":[{"name":"Use recursion","requirement":"The solution must use recursion.","penalty_multiplier":0.5}]}'
            ),
            "source-digest": (
                b"n = int(input())\nresult = 1\nwhile n > 1:\n    result *= n\n    n -= 1\nprint(result)\n"
            ),
        }[digest]

        with patch.object(
            cms_ai_grading.config,
            "ai",
            SimpleNamespace(
                enabled=True,
                provider="openai",
                endpoint=None,
                api_key="config-key",
                model="gpt-4o-mini",
                timeout=12.0,
            ),
        ):
            score, score_details, public_score, public_score_details = (
                cms_ai_grading.apply_ai_grading_to_scores(
                    task=task,
                    submission=submission,
                    file_cacher=file_cacher,
                    score=100.0,
                    score_details=[],
                    public_score=100.0,
                    public_score_details=[],
                )
            )

        self.assertEqual(score, 50.0)
        self.assertEqual(public_score, 50.0)
        self.assertEqual(
            cms_ai_grading.unwrap_score_details(score_details),
            [],
        )
        summary = cms_ai_grading.extract_ai_grading_details(score_details)
        self.assertIsNotNone(summary)
        self.assertEqual(summary["overall_multiplier"], 0.5)
        self.assertEqual(summary["rules"][0]["name"], "Use recursion")
        self.assertFalse(summary["rules"][0]["compliant"])
        self.assertEqual(summary["meta"]["provider"], "local_heuristic")
        self.assertEqual(
            cms_ai_grading.extract_ai_grading_details(public_score_details)["adjusted_score"],
            50.0,
        )
        mock_post.assert_not_called()

    @patch("cms.ai_grading._extract_pdf_text")
    def test_apply_ai_grading_to_scores_uses_statement_inference_and_local_recursion_check(
        self, mock_extract_pdf_text
    ):
        mock_extract_pdf_text.return_value = (
            "Factorial of n. The solution must use recursion."
        )

        task = SimpleNamespace(
            name="factorial",
            title="Factorial",
            attachments={},
            statements={"en": SimpleNamespace(digest="statement-digest")},
        )
        submission = SimpleNamespace(
            id=456,
            language="Python 3 / CPython",
            files={"factorial.py": SimpleNamespace(digest="source-digest")},
        )
        file_cacher = Mock()
        file_cacher.get_file_content.side_effect = lambda digest: {
            "statement-digest": b"%PDF fake",
            "source-digest": (
                b"def factorial(n):\n"
                b"    result = 1\n"
                b"    while n > 1:\n"
                b"        result *= n\n"
                b"        n -= 1\n"
                b"    return result\n"
                b"\n"
                b"print(factorial(int(input())))\n"
            ),
        }[digest]

        with patch.object(
            cms_ai_grading.config,
            "ai",
            SimpleNamespace(
                enabled=False,
                provider=None,
                endpoint=None,
                api_key=None,
                model=None,
                timeout=12.0,
            ),
        ):
            score, score_details, public_score, public_score_details = (
                cms_ai_grading.apply_ai_grading_to_scores(
                    task=task,
                    submission=submission,
                    file_cacher=file_cacher,
                    score=100.0,
                    score_details=[],
                    public_score=100.0,
                    public_score_details=[],
                )
            )

        self.assertEqual(score, 50.0)
        self.assertEqual(public_score, 50.0)
        summary = cms_ai_grading.extract_ai_grading_details(score_details)
        self.assertEqual(summary["meta"]["provider"], "local_heuristic")
        self.assertFalse(summary["rules"][0]["compliant"])
        self.assertIn("recursion", summary["rules"][0]["explanation"].lower())
        self.assertEqual(
            cms_ai_grading.extract_ai_grading_details(public_score_details)["adjusted_score"],
            50.0,
        )

    def test_apply_ai_grading_to_scores_keeps_full_score_for_recursive_solution(self):
        task = SimpleNamespace(
            name="factorial",
            title="Factorial",
            attachments={
                cms_ai_grading.AI_GRADING_RULES_FILENAME: SimpleNamespace(
                    digest="rules-digest"
                )
            },
        )
        submission = SimpleNamespace(
            id=789,
            language="Python 3 / CPython",
            files={"factorial.py": SimpleNamespace(digest="source-digest")},
        )
        file_cacher = Mock()
        file_cacher.get_file_content.side_effect = lambda digest: {
            "rules-digest": (
                b'{"rules":[{"name":"Use recursion","requirement":"The solution must use recursion.","penalty_multiplier":0.5}]}'
            ),
            "source-digest": (
                b"def factorial(n):\n"
                b"    if n <= 1:\n"
                b"        return 1\n"
                b"    return n * factorial(n - 1)\n"
                b"\n"
                b"print(factorial(int(input())))\n"
            ),
        }[digest]

        with patch.object(
            cms_ai_grading.config,
            "ai",
            SimpleNamespace(
                enabled=False,
                provider=None,
                endpoint=None,
                api_key=None,
                model=None,
                timeout=12.0,
            ),
        ):
            score, score_details, public_score, public_score_details = (
                cms_ai_grading.apply_ai_grading_to_scores(
                    task=task,
                    submission=submission,
                    file_cacher=file_cacher,
                    score=100.0,
                    score_details=[],
                    public_score=100.0,
                    public_score_details=[],
                )
            )

        self.assertEqual(score, 100.0)
        self.assertEqual(public_score, 100.0)
        summary = cms_ai_grading.extract_ai_grading_details(score_details)
        self.assertTrue(summary["rules"][0]["compliant"])
        self.assertEqual(summary["overall_multiplier"], 1.0)
        self.assertEqual(
            cms_ai_grading.extract_ai_grading_details(public_score_details)["adjusted_score"],
            100.0,
        )


if __name__ == "__main__":
    unittest.main()
