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


def _provider_selected(configured_provider: str | None, expected: str) -> bool:
    """Return whether a provider was explicitly selected."""

    if configured_provider is None:
        return False
    normalized = configured_provider.strip().lower()
    aliases = {
        "openai": {"openai"},
        "huggingface": {"huggingface", "hugging_face", "hf"},
    }
    return normalized in aliases[expected]


def _extract_json_object(text: str) -> Dict[str, Any]:
    """Parse a JSON object from a model response.

    Models often wrap JSON in code fences or add a short preamble/postamble.
    """

    candidates = [text.strip()]
    stripped = text.strip()

    if stripped.startswith("```"):
        lines = stripped.splitlines()
        if len(lines) >= 3:
            candidates.append("\n".join(lines[1:-1]).strip())

    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end != -1 and end > start:
        candidates.append(stripped[start : end + 1])

    seen = set()
    for candidate in candidates:
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        try:
            result = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(result, dict):
            return result

    raise AIError("Model response did not contain a valid JSON object")


def _raise_for_status(resp: requests.Response, provider: str) -> None:
    """Raise AIError with a more actionable message on provider failures."""

    try:
        resp.raise_for_status()
    except requests.HTTPError as exc:
        details = None
        try:
            data = resp.json()
            if isinstance(data, dict):
                error = data.get("error")
                if isinstance(error, dict):
                    details = error.get("message") or error.get("type")
                elif error:
                    details = str(error)
        except ValueError:
            pass

        if details is None:
            details = resp.text.strip()
        if details:
            details = details[:300]
            raise AIError(
                f"{provider} request failed ({resp.status_code}): {details}"
            ) from exc
        raise AIError(f"{provider} request failed ({resp.status_code})") from exc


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
    provider = getattr(ai_conf, "provider", None)

    # Allow enabling via env vars even if the config file has enabled=false.
    # This makes it easier to use free APIs (e.g. HuggingFace API key) without
    # changing the config file.
    openai_key = os.environ.get("OPENAI_API_KEY")
    hf_key = os.environ.get("HUGGINGFACE_API_KEY")
    if ai_conf.api_key and _provider_selected(provider, "openai") and not openai_key:
        openai_key = ai_conf.api_key
    if ai_conf.api_key and _provider_selected(provider, "huggingface") and not hf_key:
        hf_key = ai_conf.api_key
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
    if openai_key:
        openai_model = ai_conf.model or "gpt-3.5-turbo"
        payload = {
            "model": openai_model,
            "messages": [
                {
                    "role": "system",
                    "content": "You generate programming contest tasks. Respond with JSON containing keys: tests (list of {input, output}), solution (string), and optional meta.",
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
            _raise_for_status(resp, "OpenAI")
        except Exception as exc:
            if isinstance(exc, AIError):
                raise
            logger.exception("Failed to contact OpenAI")
            raise AIError("OpenAI request failed") from exc

        try:
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            result = _extract_json_object(content)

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
                        "You are a programming contest generator. Respond with valid JSON containing keys: "
                        "tests (list of {input, output}), solution (string), and optional meta."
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
            _raise_for_status(resp, "HuggingFace")
        except Exception as exc:
            if isinstance(exc, AIError):
                raise
            logger.exception("Failed to contact HuggingFace Inference Providers endpoint")
            raise AIError("HuggingFace request failed") from exc

        try:
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            result = _extract_json_object(content)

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
