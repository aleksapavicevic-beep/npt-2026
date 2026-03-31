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

By default, it does not call any external service, but if `cms.config.ai`
is configured with an HTTP endpoint and (optionally) an API key, it will
forward the prompt and return the parsed JSON response.

The expected response format is:
{
    "tests": [
        {"input": "...", "output": "..."},
        ...
    ],
    "solution": "...",
    "meta": { ... }   # optional
}

If the endpoint returns something else, it will be returned as-is.
"""

from __future__ import annotations

import json
import logging
import os
from typing import Any, Dict

import requests

from cms import config

logger = logging.getLogger(__name__)


class AIError(Exception):
    """Raised when the AI service cannot complete the request."""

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

    return {
        "tests": [
            {
                "input": "1 2\n",
                "output": "3\n",
            },
        ],
        "solution": "#include <stdio.h>\n\nint main() {\n    int a, b;\n    scanf(\"%d %d\", &a, &b);\n    printf(\"%d\\n\", a + b);\n    return 0;\n}\n",
        "meta": {
            "note": "AI integration is disabled; returning stub full response.",
            "model": None,
            "provider": None,
        },
    }

def _build_completion_prompt(prompt: str, inputs: list[str]) -> str:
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

def _parse_json_content(content: str) -> Dict[str, Any]:
    try:
        return json.loads(content)
    except Exception:
        start = content.find("{")
        end = content.rfind("}")
        if start != -1 and end != -1 and end > start:
            return json.loads(content[start:end + 1])
        raise

def generate_outputs_and_solution_from_inputs(prompt: str, inputs: list[str]) -> Dict[str, Any]:
    if not inputs:
        raise AIError("No existing inputs were provided.")

    ai_conf = config.ai

    openai_key = os.environ.get("OPENAI_API_KEY")
    hf_key = os.environ.get("HUGGINGFACE_API_KEY", "").strip()
    enabled = ai_conf.enabled or bool(ai_conf.endpoint) or bool(openai_key) or bool(hf_key)

    if not enabled:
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

    if ai_conf.endpoint:
        headers = {"Content-Type": "application/json"}
        if ai_conf.api_key:
            headers["Authorization"] = f"Bearer {ai_conf.api_key}"

        payload = {
            "prompt": prompt,
            "mode": "complete_from_inputs",
            "inputs": inputs,
        }
        if ai_conf.model:
            payload["model"] = ai_conf.model

        try:
            resp = requests.post(
                ai_conf.endpoint,
                json=payload,
                headers=headers,
                timeout=ai_conf.timeout,
            )
            resp.raise_for_status()
            return resp.json()
        except Exception as exc:
            logger.exception("Failed to complete outputs/solution from existing inputs")
            raise AIError("AI completion request failed") from exc

    completion_user_prompt = _build_completion_prompt(prompt, inputs)

    openai_key = ai_conf.api_key or os.environ.get("OPENAI_API_KEY")
    if openai_key:
        openai_model = ai_conf.model or "gpt-3.5-turbo"
        payload = {
            "model": openai_model,
            "messages": [
                {
                    "role": "system",
                    "content": "Return exactly one valid JSON object and no other text.",
                },
                {
                    "role": "user",
                    "content": completion_user_prompt,
                },
            ],
            "temperature": 0.2,
            "max_tokens": 1500,
        }
        headers = {
            "Authorization": f"Bearer {openai_key}",
            "Content-Type": "application/json",
        }
        try:
            resp = requests.post(
                "https://api.openai.com/v1/chat/completions",
                json=payload,
                headers=headers,
                timeout=ai_conf.timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            result = _parse_json_content(content)
            if isinstance(result, dict):
                meta = result.setdefault("meta", {})
                meta.setdefault("model", openai_model)
                meta.setdefault("provider", "openai")
            return result
        except Exception as exc:
            logger.exception("Failed to complete OpenAI outputs/solution from inputs")
            raise AIError("Invalid OpenAI completion response") from exc

    hf_key = os.environ.get("HUGGINGFACE_API_KEY", "").strip()
    if hf_key:
        model = ai_conf.model or "openai/gpt-oss-20b:fastest"
        payload = {
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": "Return exactly one valid JSON object and no other text.",
                },
                {
                    "role": "user",
                    "content": completion_user_prompt,
                },
            ],
            "temperature": 0.2,
            "max_tokens": 1500,
        }
        headers = {
            "Authorization": f"Bearer {hf_key}",
            "Content-Type": "application/json",
        }
        try:
            resp = requests.post(
                "https://router.huggingface.co/v1/chat/completions",
                json=payload,
                headers=headers,
                timeout=ai_conf.timeout,
            )
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            result = _parse_json_content(content)
            if isinstance(result, dict):
                meta = result.setdefault("meta", {})
                meta.setdefault("model", model)
                meta.setdefault("provider", "huggingface_inference_providers")
            return result
        except Exception as exc:
            logger.exception("Failed to complete HuggingFace outputs/solution from inputs")
            raise AIError("Invalid HuggingFace completion response") from exc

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
            "note": "AI integration enabled but no endpoint or supported API key provided.",
            "model": None,
            "provider": None,
        },
    }

def generate_from_prompt(prompt: str, mode: str = "full") -> Dict[str, Any]:
    """Generate a test-suite & a sample solution from a natural-language prompt.

    prompt: natural-language description of a problem.

    Returns a dict with at least the following keys:
      - "tests": list of {"input": str, "output": str}
      - "solution": str

    If the AI integration is disabled or not configured, returns a stubbed
    response.
    """

    ai_conf = config.ai

    # Allow enabling via env vars even if the config file has enabled=false.
    # This makes it easier to use free APIs (e.g. HuggingFace API key) without
    # changing the config file.
    openai_key = os.environ.get("OPENAI_API_KEY")
    hf_key = os.environ.get("HUGGINGFACE_API_KEY", "").strip()
    enabled = ai_conf.enabled or bool(ai_conf.endpoint) or bool(openai_key) or bool(hf_key)

    if not enabled:
        logger.info("AI generation is disabled; returning stub.")
        return _stub_response(mode)

    # If an endpoint is provided, use it.
    if ai_conf.endpoint:
        headers = {"Content-Type": "application/json"}
        if ai_conf.api_key:
            headers["Authorization"] = f"Bearer {ai_conf.api_key}"

        payload = {"prompt": prompt, "mode": mode}
        if ai_conf.model:
            payload["model"] = ai_conf.model

        try:
            resp = requests.post(
                ai_conf.endpoint,
                json=payload,
                headers=headers,
                timeout=ai_conf.timeout,
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.exception("Failed to contact configured AI endpoint")
            raise AIError("AI endpoint request failed") from exc

        try:
            return resp.json()
        except json.JSONDecodeError as exc:
            logger.exception("AI endpoint returned non-JSON response")
            raise AIError("Invalid response from AI endpoint") from exc

    # Otherwise, try OpenAI API if an API key is available.
    openai_key = ai_conf.api_key or os.environ.get("OPENAI_API_KEY")
    if openai_key:
        openai_model = ai_conf.model or "gpt-3.5-turbo"
        payload = {
            "model": openai_model,
            "messages": [
                {
                    "role": "system",
                    "content": _build_system_prompt(mode),
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
            "temperature": 0.2,
            "max_tokens": 1500,
        }
        headers = {
            "Authorization": f"Bearer {openai_key}",
            "Content-Type": "application/json",
        }
        try:
            resp = requests.post(
                "https://api.openai.com/v1/chat/completions",
                json=payload,
                headers=headers,
                timeout=ai_conf.timeout,
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.exception("Failed to contact OpenAI")
            raise AIError("OpenAI request failed") from exc

        try:
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            result = _parse_json_content(content)

            if isinstance(result, dict):
                meta = result.setdefault("meta", {})
                meta.setdefault("model", openai_model)
                meta.setdefault("provider", "openai")

            return result
        except Exception as exc:
            logger.exception("Failed to parse OpenAI response")
            raise AIError("Invalid OpenAI response") from exc

    # Otherwise try HuggingFace Inference Providers (router) if an API key is available.
    # Uses the OpenAI-compatible /v1/chat/completions endpoint:
    #   https://huggingface.co/docs/inference-providers#openai-compatible-chat-completions
    hf_key = os.environ.get("HUGGINGFACE_API_KEY", "").strip()
    if hf_key:
        model = ai_conf.model or "openai/gpt-oss-20b:fastest"
        headers = {
            "Authorization": f"Bearer {hf_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": _build_system_prompt(mode),
                },
                {
                    "role": "user",
                    "content": prompt,
                },
            ],
            "temperature": 0.2,
            # Note: max_tokens is an OpenAI parameter. Some providers may ignore it.
            "max_tokens": 1500,
        }
        try:
            resp = requests.post(
                "https://router.huggingface.co/v1/chat/completions",
                json=payload,
                headers=headers,
                timeout=ai_conf.timeout,
            )
            resp.raise_for_status()
        except Exception as exc:
            logger.exception("Failed to contact HuggingFace Inference Providers endpoint")
            raise AIError("HuggingFace request failed") from exc

        try:
            data = resp.json()
            content = data["choices"][0]["message"]["content"]

            # Attempt to parse JSON from the output.
            try:
                result = _parse_json_content(content)
            except Exception:
                # Try to find a JSON substring.
                start = content.find("{")
                end = content.rfind("}")
                if start != -1 and end != -1 and end > start:
                    result = json.loads(content[start : end + 1])
                else:
                    raise

            # Ensure we always expose what model & provider were used.
            if isinstance(result, dict):
                meta = result.setdefault("meta", {})
                meta.setdefault("model", model)
                meta.setdefault("provider", "huggingface_inference_providers")

            return result
        except Exception as exc:
            logger.exception("Failed to parse HuggingFace response")
            raise AIError("Invalid HuggingFace response") from exc

    logger.info("AI is enabled but no endpoint or API key configured; returning stub.")
    result = _stub_response(mode)
    meta = result.setdefault("meta", {})
    meta["note"] = (
        "AI integration enabled but no endpoint or supported API key provided. "
        "Set OPENAI_API_KEY or HUGGINGFACE_API_KEY, or configure [ai].endpoint."
    )
    return result
