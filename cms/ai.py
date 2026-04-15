#!/usr/bin/env python3

# Contest Management System - http://cms-dev.github.io/
# Copyright © 2010-2026 CMS contributors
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
# along with this program. If not, see <http://www.gnu.org/licenses/>.

"""AI integration helpers.

This module provides a small abstraction for generating test cases and
solutions based on a natural-language problem description.

If `cms.config.ai` is configured with an HTTP endpoint and/or API key,
requests are forwarded to a supported LLM provider through the LLMClient
interface.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict, List

import requests

from cms import config

logger = logging.getLogger(__name__)


class AIError(Exception):
    """Raised when the AI service cannot complete the request."""


class LLMClient:
    """Interface for communication with an LLM provider."""

    OPENAI_URL = "https://api.openai.com/v1/chat/completions"
    HUGGINGFACE_URL = "https://router.huggingface.co/v1/chat/completions"

    def __init__(self, timeout: int | None = None):
        self.ai_conf = config.ai
        self.timeout = timeout if timeout is not None else self.ai_conf.timeout

    def _custom_endpoint(self) -> str:
        return self.ai_conf.endpoint

    def _custom_api_key(self) -> str | None:
        return getattr(self.ai_conf, "api_key", None)

    def _configured_model(self) -> str | None:
        return getattr(self.ai_conf, "model", None)

    def _openai_key(self) -> str | None:
        return self._custom_api_key() or os.environ.get("OPENAI_API_KEY")

    def _huggingface_key(self) -> str:
        return os.environ.get("HUGGINGFACE_API_KEY", "").strip()

    def is_enabled(self) -> bool:
        return (
            bool(self.ai_conf.enabled)
            or bool(self._custom_endpoint())
            or bool(self._openai_key())
            or bool(self._huggingface_key())
        )

    def _detect_provider(self) -> str | None:
        if self._custom_endpoint():
            return "custom"
        if self._openai_key():
            return "openai"
        if self._huggingface_key():
            return "huggingface"
        return None

    def _build_headers(self, api_key: str | None = None) -> Dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"
        return headers

    def send_message(self, role: str, content: str, model: str | None = None, **extra_payload) -> Dict[str, Any]:
        return self.send_messages(
            messages=[{"role": role, "content": content}],
            model=model,
            **extra_payload,
        )

    def send_messages(
        self,
        messages: List[Dict[str, str]],
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1500,
        **extra_payload,
    ) -> Dict[str, Any]:
        provider = self._detect_provider()
        if provider is None:
            raise AIError("No AI provider is configured.")

        if provider == "custom":
            return self._send_to_custom_endpoint(messages, model=model, **extra_payload)

        if provider == "openai":
            return self._send_to_openai(
                messages,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                **extra_payload,
            )

        if provider == "huggingface":
            return self._send_to_huggingface(
                messages,
                model=model,
                temperature=temperature,
                max_tokens=max_tokens,
                **extra_payload,
            )

        raise AIError("Unsupported AI provider.")

    def _send_to_custom_endpoint(
        self,
        messages: List[Dict[str, str]],
        model: str | None = None,
        **extra_payload,
    ) -> Dict[str, Any]:
        payload: Dict[str, Any] = {"messages": messages}
        chosen_model = model or self._configured_model()
        if chosen_model:
            payload["model"] = chosen_model
        payload.update(extra_payload)

        try:
            response = requests.post(
                self._custom_endpoint(),
                headers=self._build_headers(self._custom_api_key()),
                json=payload,
                timeout=self.timeout,
            )
            response.raise_for_status()
            return response.json()
        except Exception as exc:
            logger.exception("Failed to contact configured AI endpoint")
            raise AIError("AI endpoint request failed") from exc

    def _send_to_openai(
        self,
        messages: List[Dict[str, str]],
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1500,
        **extra_payload,
    ) -> Dict[str, Any]:
        openai_model = model or self._configured_model() or "gpt-3.5-turbo"
        payload: Dict[str, Any] = {
            "model": openai_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        payload.update(extra_payload)

        try:
            response = requests.post(
                self.OPENAI_URL,
                headers=self._build_headers(self._openai_key()),
                json=payload,
                timeout=self.timeout,
            )
            response.raise_for_status()
            return response.json()
        except Exception as exc:
            logger.exception("Failed to contact OpenAI")
            raise AIError("OpenAI request failed") from exc

    def _send_to_huggingface(
        self,
        messages: List[Dict[str, str]],
        model: str | None = None,
        temperature: float = 0.2,
        max_tokens: int = 1500,
        **extra_payload,
    ) -> Dict[str, Any]:
        hf_model = model or self._configured_model() or "openai/gpt-oss-20b:fastest"
        payload: Dict[str, Any] = {
            "model": hf_model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        payload.update(extra_payload)

        try:
            response = requests.post(
                self.HUGGINGFACE_URL,
                headers=self._build_headers(self._huggingface_key()),
                json=payload,
                timeout=self.timeout,
            )
            response.raise_for_status()
            return response.json()
        except Exception as exc:
            logger.exception("Failed to contact HuggingFace Inference Providers endpoint")
            raise AIError("HuggingFace request failed") from exc

    def extract_content(self, response_json: Dict[str, Any]) -> str:
        if "content" in response_json and isinstance(response_json["content"], str):
            return response_json["content"]

        if "choices" in response_json and response_json["choices"]:
            message = response_json["choices"][0].get("message", {})
            return message.get("content", "")

        raise AIError("LLM response does not contain message content.")

    def parse_json_content(self, content: str) -> Dict[str, Any]:
        try:
            return json.loads(content)
        except Exception:
            start = content.find("{")
            end = content.rfind("}")
            if start != -1 and end != -1 and end > start:
                try:
                    return json.loads(content[start:end + 1])
                except Exception as exc:
                    raise AIError("Invalid JSON in AI response") from exc
            raise AIError("Invalid JSON in AI response")

    def add_provider_metadata(self, result: Dict[str, Any], model: str | None = None) -> Dict[str, Any]:
        provider = self._detect_provider()
        meta = result.setdefault("meta", {})

        if provider == "custom":
            meta.setdefault("model", model or self._configured_model())
            meta.setdefault("provider", "custom_endpoint")
        elif provider == "openai":
            meta.setdefault("model", model or self._configured_model() or "gpt-3.5-turbo")
            meta.setdefault("provider", "openai")
        elif provider == "huggingface":
            meta.setdefault("model", model or self._configured_model() or "openai/gpt-oss-20b:fastest")
            meta.setdefault("provider", "huggingface_inference_providers")
        else:
            meta.setdefault("model", None)
            meta.setdefault("provider", None)

        return result


def _build_system_prompt(mode: str) -> str:
    if mode == "tests_only":
        return (
            "Return exactly one valid JSON object and no other text. "
            'The JSON must contain these keys: '
            '"tests" (an array of at least 3 objects, each with string field "input"), '
            'and optionally "meta" (an object). '
            'Each "input" must contain the full raw contest input for one test case. '
            "Do not include outputs. Do not include solution code. "
            "Output must be strictly valid JSON only. "
            "Do not include markdown fences, comments outside the JSON, placeholders, or any extra text."
        )

    if mode == "solution_only":
        return (
            "Return exactly one valid JSON object and no other text. "
            'The JSON must contain these keys: '
            '"solution" (a string containing only the complete source file in the required language), '
            'and optionally "meta" (an object). '
            '"solution" must contain only code and must be a complete, compilable program. '
            "The code must be properly formatted across multiple lines with standard indentation and line breaks, as written by a real programmer. Do not put the entire code on a single line. "
            "If the problem statement does not explicitly require a language, use C. "
            "Generate the simplest correct beginner-friendly solution. "
            "Do not include tests. Do not include outputs. "
            "Output must be strictly valid JSON only. "
            "Do not include markdown fences, comments outside the JSON, placeholders, or any extra text."
        )

    if mode == "generator_and_solution":
        return (
            "Return exactly one valid JSON object and no other text. "
            "The JSON must contain these keys: "
            '"input_generator" (a string containing only a complete source file that generates valid input for the task), '
            '"solution" (a string containing only the complete source file in the required language that solves the task), '
            'and optionally "meta" (an object). '
            '"input_generator" must contain only code and must be a complete, compilable program. '
            '"solution" must contain only code and must be a complete, compilable program. '
            "Both programs must be properly formatted across multiple lines with standard indentation and line breaks, as written by a real programmer. "
            "Do not put the entire code on a single line. "
            "If the problem statement does not explicitly require a language, use C for both programs. "
            "The input generator must generate valid random input for the described task. "
            "The input generator MUST strictly follow the input format and all stated or implied constraints from the problem description. "
            "Do not invent unrelated fields, extra lines, extra tokens, or extra sections. "
            "If the task uses integers, keep them inside the valid range and use reasonable values unless the task explicitly requires very large edge cases. "
            "If the task uses arrays, strings, graphs, or matrices, their sizes and contents must stay within valid bounds and match the exact required format. "
            "If the task uses strings, generate only strings that match the required alphabet, structure, and length limits. "
            "Prefer natural, meaningful, and human-readable values whenever possible rather than meaningless random noise. "
            "If the task is about words or text, prefer readable lowercase words, simple structured strings, or intentionally constructed examples instead of arbitrary gibberish, unless the statement explicitly requires arbitrary strings. "
            "Do not generate absurdly long strings, huge arrays, enormous numbers, or nonsensical random data unless the problem constraints explicitly allow and require them. "
            "Prefer realistic valid examples covering small, medium, and boundary cases while remaining inside the allowed limits. "
            "Include edge cases in the generator's distribution, not just ordinary random cases. "
            "If the task has a natural notion of positive and negative examples, the generator should be able to produce both kinds across different seeds. "
            "If the task checks a property such as palindrome, ordering, equality, uniqueness, validity, membership, balance, feasibility, or consistency, ensure that different seeds can produce both satisfying and non-satisfying inputs. "
            "Use a healthy mix of ordinary cases, tricky counterexamples, and edge cases across seeds. "
            "If some constraints are missing, infer conservative reasonable limits from the task statement and keep generated inputs modest rather than extreme. "
            "The input generator MUST depend on an external seed. "
            "It must read the seed from command-line argument argv[1] if available; otherwise from environment variable CMS_GENERATION_SEED if available; otherwise fall back to current time. "
            "Different seeds must normally produce different valid inputs. "
            "Do not hardcode a fixed sample input unless the task itself has only one possible valid input. "
            "The solution must correctly solve the described task for such generated input. "
            "Do not include tests. Do not include outputs. "
            "Output must be strictly valid JSON only. "
            "Do not include markdown fences, comments outside the JSON, placeholders, or any extra text."
        )

    return (
        "Return exactly one valid JSON object and no other text. "
        'The JSON must contain these keys: '
        '"tests" (an array of at least 3 objects, each with string fields "input" and "output"), '
        '"solution" (a string containing only the complete source file in the required language), '
        'and optionally "meta" (an object). '
        "Each test case must be correct and internally consistent. "
        'Each "input" must contain the full raw contest input for one test case, '
        'and each "output" must contain the exact expected output for that input. '
        '"solution" must contain only code and must be a complete, compilable program. '
        "The code must be properly formatted across multiple lines with standard indentation and line breaks, as written by a real programmer. Do not put the entire code on a single line. "
        "If the problem statement does not explicitly require a language, use C. "
        "Generate the simplest correct beginner-friendly solution. "
        "Output must be strictly valid JSON only. "
        "Do not include markdown fences, comments outside the JSON, placeholders, or any extra text."
    )


def _stub_response(mode: str) -> Dict[str, Any]:
    if mode == "tests_only":
        return {
            "tests": [
                {"input": "1 2\n"},
                {"input": "5 7\n"},
                {"input": "10 20\n"},
            ],
            "meta": {
                "note": "AI integration is disabled; returning stub test inputs only.",
                "model": None,
                "provider": None,
            },
        }

    if mode == "solution_only":
        return {
            "solution": "#include <stdio.h>\n\nint main() {\n    int a, b;\n    scanf(\"%d %d\", &a, &b);\n    printf(\"%d\\n\", a + b);\n    return 0;\n}\n",
            "meta": {
                "note": "AI integration is disabled; returning stub solution only response.",
                "model": None,
                "provider": None,
            },
        }

    if mode == "generator_and_solution":
        return {
            "input_generator": (
                "#include <stdio.h>\n"
                "#include <stdlib.h>\n"
                "#include <time.h>\n"
                "\n"
                "int main(int argc, char **argv) {\n"
                "    unsigned int seed;\n"
                "    char *env_seed;\n"
                "\n"
                "    if (argc > 1) {\n"
                "        seed = (unsigned int)strtoul(argv[1], NULL, 10);\n"
                "    } else {\n"
                '        env_seed = getenv("CMS_GENERATION_SEED");\n'
                "        if (env_seed != NULL) {\n"
                "            seed = (unsigned int)strtoul(env_seed, NULL, 10);\n"
                "        } else {\n"
                "            seed = (unsigned int)time(NULL);\n"
                "        }\n"
                "    }\n"
                "\n"
                "    srand(seed);\n"
                '    printf("%d %d\\n", rand() % 100 + 1, rand() % 100 + 1);\n'
                "    return 0;\n"
                "}\n"
            ),
            "solution": '#include <stdio.h>\n\nint main() {\n    int a, b;\n    scanf("%d %d", &a, &b);\n    printf("%d\\n", a + b);\n    return 0;\n}\n',
            "meta": {
                "note": "AI integration is disabled; returning stub generator and solution response.",
                "model": None,
                "provider": None,
            },
        }

    return {
        "tests": [
            {
                "input": "1 2\n",
                "output": "3\n",
            },
            {
                "input": "5 7\n",
                "output": "12\n",
            },
            {
                "input": "10 20\n",
                "output": "30\n",
            },
        ],
        "solution": "#include <stdio.h>\n\nint main() {\n    int a, b;\n    scanf(\"%d %d\", &a, &b);\n    printf(\"%d\\n\", a + b);\n    return 0;\n}\n",
        "meta": {
            "note": "AI integration is disabled; returning stub full response.",
            "model": None,
            "provider": None,
        },
    }


def _build_completion_prompt(prompt: str, inputs: List[str]) -> str:
    lines = [
        "Problem description:",
        prompt,
        "",
        "Use exactly these test inputs:",
    ]

    for idx, input_text in enumerate(inputs, start=1):
        lines.append(f"Test {idx} input:")
        lines.append(input_text)

    lines.extend([
        "",
        "Return exactly one valid JSON object and no other text.",
        'The JSON must contain these keys: '
        '"tests" (an array of objects, each with string fields "input" and "output"), '
        '"solution" (a string containing only the complete source file in the required language), '
        'and optionally "meta" (an object).',
        "You must preserve the provided inputs exactly as they were given.",
        "Generate the correct output for each provided input.",
        "Also generate the simplest correct beginner-friendly complete solution in C.",
        "Do not add new tests. Do not modify the inputs. Output strictly valid JSON only.",
    ])
    return "\n".join(lines)


def generate_outputs_and_solution_from_inputs(prompt: str, inputs: List[str]) -> Dict[str, Any]:
    if not inputs:
        raise AIError("No existing inputs were provided.")

    client = LLMClient()

    if not client.is_enabled():
        tests = []
        for input_text in inputs:
            tests.append({
                "input": input_text,
                "output": "3\n",
            })
        return {
            "tests": tests,
            "solution": "#include <stdio.h>\n\nint main() {\n    int a, b;\n    scanf(\"%d %d\", &a, &b);\n    printf(\"%d\\n\", a + b);\n    return 0;\n}\n",
            "meta": {
                "note": "AI integration is disabled; returning stub completion response.",
                "model": None,
                "provider": None,
            },
        }

    user_prompt = _build_completion_prompt(prompt, inputs)

    provider = client._detect_provider()
    if provider == "custom":
        result = client.send_messages(
            messages=[
                {"role": "user", "content": user_prompt},
            ],
            mode="complete_from_inputs",
            inputs=inputs,
            prompt=prompt,
        )
        if isinstance(result, dict):
            return client.add_provider_metadata(result)
        raise AIError("Invalid response from AI endpoint")

    response_json = client.send_messages(
        messages=[
            {"role": "system", "content": "Return exactly one valid JSON object and no other text."},
            {"role": "user", "content": user_prompt},
        ]
    )
    content = client.extract_content(response_json)
    result = client.parse_json_content(content)
    return client.add_provider_metadata(result)


def generate_from_prompt(prompt: str, mode: str = "full") -> Dict[str, Any]:
    """Generate task artifacts from a natural-language prompt."""

    client = LLMClient()

    if not client.is_enabled():
        logger.info("AI generation is disabled; returning stub.")
        return _stub_response(mode)

    provider = client._detect_provider()

    if provider == "custom":
        result = client.send_messages(
            messages=[
                {"role": "user", "content": prompt},
            ],
            mode=mode,
            prompt=prompt,
        )
        if isinstance(result, dict):
            return client.add_provider_metadata(result)
        raise AIError("Invalid response from AI endpoint")

    response_json = client.send_messages(
        messages=[
            {"role": "system", "content": _build_system_prompt(mode)},
            {"role": "user", "content": prompt},
        ]
    )
    content = client.extract_content(response_json)
    result = client.parse_json_content(content)
    return client.add_provider_metadata(result)
