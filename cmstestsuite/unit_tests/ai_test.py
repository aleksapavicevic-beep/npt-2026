#!/usr/bin/env python3

"""Tests for the AI integration helpers."""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from cms import ai as cms_ai


class TestAIHelpers(unittest.TestCase):
    def test_extract_json_object_accepts_code_fences(self):
        text = """```json
{"tests":[{"input":"1 2\\n","output":"3\\n"}],"solution":"print(3)"}
```"""

        result = cms_ai._extract_json_object(text)

        self.assertEqual(result["tests"][0]["output"], "3\n")
        self.assertEqual(result["solution"], "print(3)")

    def test_extract_json_object_accepts_surrounding_text(self):
        text = (
            'Here is the generated task.\n'
            '{"tests":[{"input":"1\\n","output":"1\\n"}],"solution":"print(1)"}\n'
            "Hope this helps."
        )

        result = cms_ai._extract_json_object(text)

        self.assertEqual(result["tests"][0]["input"], "1\n")

    @patch.dict("os.environ", {}, clear=True)
    @patch("cms.ai.requests.post")
    def test_generate_from_prompt_uses_configured_openai_key(self, mock_post):
        mock_response = Mock()
        mock_response.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": (
                            '{"tests":[{"input":"2 2\\n","output":"4\\n"}],'
                            '"solution":"print(4)"}'
                        )
                    }
                }
            ]
        }
        mock_response.raise_for_status.return_value = None
        mock_post.return_value = mock_response

        with patch.object(
            cms_ai.config,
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
            result = cms_ai.generate_from_prompt("sum two numbers")

        self.assertEqual(result["meta"]["provider"], "openai")
        self.assertEqual(result["meta"]["model"], "gpt-4o-mini")
        mock_post.assert_called_once()
        self.assertEqual(
            mock_post.call_args.kwargs["headers"]["Authorization"],
            "Bearer config-key",
        )

    @patch.dict("os.environ", {"OPENAI_API_KEY": "env-key"}, clear=True)
    @patch("cms.ai.requests.post")
    def test_generate_from_prompt_parses_fenced_openai_json(self, mock_post):
        mock_response = Mock()
        mock_response.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": """```json
{"tests":[{"input":"3 5\\n","output":"8\\n"}],"solution":"print(8)"}
```"""
                    }
                }
            ]
        }
        mock_response.raise_for_status.return_value = None
        mock_post.return_value = mock_response

        with patch.object(
            cms_ai.config,
            "ai",
            SimpleNamespace(
                enabled=True,
                provider=None,
                endpoint=None,
                api_key=None,
                model=None,
                timeout=12.0,
            ),
        ):
            result = cms_ai.generate_from_prompt("add two integers")

        self.assertEqual(result["tests"][0]["output"], "8\n")
        self.assertEqual(result["meta"]["provider"], "openai")


if __name__ == "__main__":
    unittest.main()
