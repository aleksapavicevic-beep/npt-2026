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


def generate_from_prompt(prompt: str) -> Dict[str, Any]:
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
        return {
            "tests": [
                {
                    "input": "1 2\n",
                    "output": "3\n",
                },
            ],
            "solution": "# Stub solution\nprint(sum(map(int, input().split())))\n",
            "meta": {
                "note": "AI integration is disabled; enable [ai].enabled = true and configure [ai].endpoint or set OPENAI_API_KEY / HUGGINGFACE_API_KEY.",
                "model": None,
                "provider": None,
            },
        }

    # If an endpoint is provided, use it.
    if ai_conf.endpoint:
        headers = {"Content-Type": "application/json"}
        if ai_conf.api_key:
            headers["Authorization"] = f"Bearer {ai_conf.api_key}"

        payload = {"prompt": prompt}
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
                    "content": (
                        "Return exactly one valid JSON object and no other text. "
                        "The JSON must contain these keys: "
                        '"tests" (an array of at least 3 objects, each with string fields '
                        '"input" and "output"), '
                        '"solution" (a string containing only the complete source file in the required language), '
                        'and optionally "meta" (an object). '
                        "Each test case must be correct and internally consistent. "
                        'Each "input" must contain the full raw contest input for one test case, '
                        'and each "output" must contain the exact expected output for that input. '
                        '"solution" must contain only code and must be a complete, compilable program '
                        "with all necessary imports/includes, declarations, helper functions, and the full entry point. "
                        "The solution must be as simple, clean, and beginner-friendly as possible. "
                        "Strongly prefer the most straightforward C approach over clever, abstract, compressed, or highly optimized solutions unless the problem strictly requires otherwise. "
                        "Use simple control flow, simple data structures, clear step-by-step logic, and readable variable names. "
                        "Avoid advanced techniques, unnecessary abstractions, macros, tricky syntax, recursion when an iterative solution is simpler, and any feature that makes the code harder for a beginner to understand. "
                        "Keep the code clean and minimal, but fully correct. "
                        "Use the latest stable version of the required programming language. "
                        "If the problem statement does not explicitly require a language, use C. "
                        "If multiple languages are possible, choose C. "
                        "Generate the solution in C whenever allowed. "
                        "Assume C by default and strongly prefer C unless the task explicitly forbids it. "
                        "Do not use Python unless the problem explicitly requires Python. "
                        'Never output pseudocode. Never output explanation text inside "solution". '
                        "If code is returned in a language other than the required one or default C, the response is invalid. "
                        "Output must be strictly valid JSON only. "
                        "Do not include markdown fences, comments outside the JSON, placeholders, or any extra text. "
                        'Problem: """{problem_statement}"""'
                    ),
                },
                {"role": "user", "content": prompt},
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
            result = json.loads(content)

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
                    "content": (
                        "Return exactly one valid JSON object and no other text. "
                        "The JSON must contain these keys: "
                        '"tests" (an array of at least 3 objects, each with string fields '
                        '"input" and "output"), '
                        '"solution" (a string containing only the complete source file in the required language), '
                        'and optionally "meta" (an object). '
                        "Each test case must be correct and internally consistent. "
                        'Each "input" must contain the full raw contest input for one test case, '
                        'and each "output" must contain the exact expected output for that input. '
                        '"solution" must contain only code and must be a complete, compilable program. '
                        "Unless the problem explicitly requires another language, generate the solution in C. "
                        "When using C, use a traditional educational C style: simple procedural code, standard headers, explicit logic, clear variable names, simple loops, simple conditionals, arrays, and basic helper functions only when useful. "
                        "Prefer the simplest correct approach that a beginner would understand immediately. "
                        "Do not use clever tricks, compressed one-liners, heavy abstractions, advanced optimizations, unnecessary macros, recursion if iteration is simpler, or anything that makes the code look less like classic plain C. "
                        "Do not use C++ features or C++ syntax. "
                        "Do not use Python unless the problem explicitly requires Python. "
                        "Never output pseudocode. "
                        'Never output explanation text inside "solution". '
                        'If C is allowed, "solution" must be plain, traditional, readable C code. '
                        "Output must be strictly valid JSON only. "
                        "Do not include markdown fences, comments outside the JSON, placeholders, or any extra text. "
                        'Problem: """{problem_statement}"""'
                    ),
                },
                {"role": "user", "content": prompt},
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
                result = json.loads(content)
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
    return {
        "tests": [
            {
                "input": "1 2\n",
                "output": "3\n",
            },
        ],
        "solution": "# Stub solution\nprint(sum(map(int, input().split())))\n",
        "meta": {
            "note": "AI integration enabled but no endpoint or supported API key provided. Set OPENAI_API_KEY or HUGGINGFACE_API_KEY, or configure [ai].endpoint."
        },
    }
