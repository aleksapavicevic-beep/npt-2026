#!/usr/bin/env python3

import os
import re
import secrets
import subprocess
import tempfile
import time
from typing import Dict, List


COMPILE_TIMEOUT = 10
RUN_TIMEOUT = 2
MAX_UNIQUE_GENERATION_ATTEMPTS = 20
TIME_BASED_GENERATOR_BACKOFF_SECONDS = 1.1

MAX_GENERATED_INPUT_CHARS = 20000
MAX_GENERATED_INPUT_LINES = 500
MAX_GENERATED_LINE_CHARS = 1000
MAX_TOKEN_CHARS = 256
MAX_ABS_INTEGER = 10**9
MAX_GENERATED_OUTPUT_CHARS = 20000
MAX_GENERATED_OUTPUT_LINES = 500
MAX_PREVIEW_SCALAR_TOKENS = 4
MAX_PREVIEW_SINGLE_SCALAR = 20000
MAX_PREVIEW_FEW_SCALARS = 100000


LANGUAGE_CONFIG = {
    "c": {
        "source_file": "main.c",
        "binary_file": "main",
        "compile_cmd": lambda source_path, binary_path: [
            "gcc",
            source_path,
            "-O2",
            "-std=c11",
            "-o",
            binary_path,
        ],
        "run_cmd": lambda source_path, binary_path: [binary_path],
    },
    "cpp": {
        "source_file": "main.cpp",
        "binary_file": "main",
        "compile_cmd": lambda source_path, binary_path: [
            "g++",
            source_path,
            "-O2",
            "-std=c++17",
            "-o",
            binary_path,
        ],
        "run_cmd": lambda source_path, binary_path: [binary_path],
    },
    "python": {
        "source_file": "main.py",
        "binary_file": None,
        "compile_cmd": None,
        "run_cmd": lambda source_path, binary_path: ["python3", source_path],
    },
    "java": {
        "source_file": "Main.java",
        "binary_file": None,
        "compile_cmd": lambda source_path, binary_path: [
            "javac",
            source_path,
        ],
        "run_cmd": lambda source_path, binary_path: [
            "java",
            "-cp",
            os.path.dirname(source_path),
            "Main",
        ],
    },
}


def _normalize_language(language: str) -> str:
    if not language:
        return "c"

    normalized = language.strip().lower()

    aliases = {
        "c++": "cpp",
        "cc": "cpp",
        "cxx": "cpp",
        "py": "python",
    }

    return aliases.get(normalized, normalized)


def _extract_java_class_name(source_code: str) -> str:
    public_match = re.search(
        r"public\s+class\s+([A-Za-z_][A-Za-z0-9_]*)",
        source_code,
    )
    if public_match:
        return public_match.group(1)

    class_match = re.search(
        r"class\s+([A-Za-z_][A-Za-z0-9_]*)",
        source_code,
    )
    if class_match:
        return class_match.group(1)

    return "Main"


def _make_generation_seed() -> str:
    return f"{time.time_ns()}-{secrets.token_hex(8)}"


def _generator_likely_uses_external_seed(source_code: str, language: str) -> bool:
    normalized_language = _normalize_language(language)
    markers = {
        "c": ("argv[1]", "CMS_GENERATION_SEED", "getenv(", "strtoul("),
        "cpp": ("argv[1]", "CMS_GENERATION_SEED", "getenv(", "strtoul("),
        "python": ("sys.argv", "CMS_GENERATION_SEED", "os.environ", "os.getenv"),
        "java": ("args[", "CMS_GENERATION_SEED", "System.getenv"),
    }

    for marker in markers.get(normalized_language, ()):
        if marker in source_code:
            return True
    return False


def _generator_uses_wall_clock(source_code: str, language: str) -> bool:
    normalized_language = _normalize_language(language)
    markers = {
        "c": ("time(", "clock_gettime(", "gettimeofday("),
        "cpp": ("time(", "chrono::", "system_clock"),
        "python": ("time.time(", "datetime.now(", "time_ns("),
        "java": ("System.currentTimeMillis", "System.nanoTime", "Instant.now"),
    }

    for marker in markers.get(normalized_language, ()):
        if marker in source_code:
            return True
    return False


def _is_printable_input_char(ch: str) -> bool:
    return ch == "\n" or ch == "\t" or (" " <= ch <= "~")


def _validate_generated_input(input_text: str) -> Dict[str, str]:
    if not input_text:
        return {
            "ok": False,
            "stage": "sanity",
            "output": "Generated input is empty.",
        }

    if len(input_text) > MAX_GENERATED_INPUT_CHARS:
        return {
            "ok": False,
            "stage": "sanity",
            "output": (
                f"Generated input is too large "
                f"({len(input_text)} chars > {MAX_GENERATED_INPUT_CHARS})."
            ),
        }

    lines = input_text.splitlines()
    if len(lines) > MAX_GENERATED_INPUT_LINES:
        return {
            "ok": False,
            "stage": "sanity",
            "output": (
                f"Generated input has too many lines "
                f"({len(lines)} > {MAX_GENERATED_INPUT_LINES})."
            ),
        }

    for idx, line in enumerate(lines, start=1):
        if len(line) > MAX_GENERATED_LINE_CHARS:
            return {
                "ok": False,
                "stage": "sanity",
                "output": (
                    f"Generated input line {idx} is too long "
                    f"({len(line)} chars > {MAX_GENERATED_LINE_CHARS})."
                ),
            }

    for idx, ch in enumerate(input_text):
        if not _is_printable_input_char(ch):
            return {
                "ok": False,
                "stage": "sanity",
                "output": (
                    "Generated input contains non-printable or unsupported "
                    f"character at position {idx}."
                ),
            }

    tokens = input_text.split()
    if not tokens:
        return {
            "ok": False,
            "stage": "sanity",
            "output": "Generated input contains no tokens.",
        }

    for token in tokens:
        if len(token) > MAX_TOKEN_CHARS:
            return {
                "ok": False,
                "stage": "sanity",
                "output": (
                    f"Generated input contains an excessively long token "
                    f"({len(token)} chars > {MAX_TOKEN_CHARS})."
                ),
            }

        if re.fullmatch(r"[+-]?\d+", token):
            try:
                value = int(token)
            except Exception:
                return {
                    "ok": False,
                    "stage": "sanity",
                    "output": "Generated input contains an invalid integer token.",
                }

            if abs(value) > MAX_ABS_INTEGER:
                return {
                    "ok": False,
                    "stage": "sanity",
                    "output": (
                        f"Generated input contains a suspiciously large integer "
                        f"({value}); refusing preview values above ±{MAX_ABS_INTEGER}."
                    ),
                }

    if _generated_input_looks_preview_heavy(input_text):
        return {
            "ok": False,
            "stage": "sanity",
            "output": (
                "Generated input uses scalar values that are too large for a "
                "reliable preview run. Tighten the generator constraints or "
                "emit smaller seed-driven cases."
            ),
        }

    return {
        "ok": True,
        "stage": "done",
        "output": "",
    }


def _validate_generated_output(output_text: str) -> Dict[str, str]:
    if len(output_text) > MAX_GENERATED_OUTPUT_CHARS:
        return {
            "ok": False,
            "stage": "sanity",
            "output": (
                f"Generated output is too large "
                f"({len(output_text)} chars > {MAX_GENERATED_OUTPUT_CHARS})."
            ),
        }

    lines = output_text.splitlines()
    if len(lines) > MAX_GENERATED_OUTPUT_LINES:
        return {
            "ok": False,
            "stage": "sanity",
            "output": (
                f"Generated output has too many lines "
                f"({len(lines)} > {MAX_GENERATED_OUTPUT_LINES})."
            ),
        }

    return {
        "ok": True,
        "stage": "done",
        "output": "",
    }


def _generated_input_looks_preview_heavy(input_text: str) -> bool:
    tokens = input_text.split()
    if not tokens or len(tokens) > MAX_PREVIEW_SCALAR_TOKENS:
        return False

    integer_values = []
    for token in tokens:
        if not re.fullmatch(r"[+-]?\d+", token):
            return False
        try:
            integer_values.append(abs(int(token)))
        except Exception:
            return False

    if not integer_values:
        return False

    max_value = max(integer_values)
    if len(integer_values) == 1 and max_value > MAX_PREVIEW_SINGLE_SCALAR:
        return True

    if max_value > MAX_PREVIEW_FEW_SCALARS:
        return True

    return False


def _solution_failure_looks_retryable(error_output: str, generated_input: str) -> bool:
    normalized = error_output.lower()
    retryable_markers = (
        "exceeds the limit",
        "int string conversion",
        "maximum recursion depth exceeded",
        "memoryerror",
        "out of memory",
        "overflowerror",
    )
    if any(marker in normalized for marker in retryable_markers):
        return True

    if "timed out" in normalized and _generated_input_looks_preview_heavy(generated_input):
        return True

    return False


def _run_subprocess(
    command: List[str],
    input_text: str = "",
    timeout: int = RUN_TIMEOUT,
    extra_env: Dict[str, str] | None = None,
) -> Dict[str, str]:
    env = os.environ.copy()
    if extra_env:
        env.update(extra_env)

    try:
        result = subprocess.run(
            command,
            input=input_text,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            env=env,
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

    if result.returncode != 0:
        return {
            "ok": False,
            "stage": "run",
            "output": result.stderr,
        }

    return {
        "ok": True,
        "stage": "done",
        "output": result.stdout,
    }


def _compile_and_run_code(
    source_code: str,
    language: str = "c",
    input_text: str = "",
    program_args: List[str] | None = None,
    extra_env: Dict[str, str] | None = None,
) -> Dict[str, str]:
    normalized_language = _normalize_language(language)

    if normalized_language not in LANGUAGE_CONFIG:
        return {
            "ok": False,
            "stage": "config",
            "output": f"Unsupported language: {language}",
        }

    config = LANGUAGE_CONFIG[normalized_language]
    program_args = program_args or []

    with tempfile.TemporaryDirectory() as tmpdir:
        if normalized_language == "java":
            class_name = _extract_java_class_name(source_code)
            source_filename = f"{class_name}.java"
            source_path = os.path.join(tmpdir, source_filename)
            binary_path = None
        else:
            source_path = os.path.join(tmpdir, config["source_file"])
            binary_file = config.get("binary_file")
            binary_path = os.path.join(tmpdir, binary_file) if binary_file else None

        with open(source_path, "w", encoding="utf-8") as file:
            file.write(source_code)

        compile_cmd_builder = config.get("compile_cmd")
        if compile_cmd_builder is not None:
            try:
                compile_result = subprocess.run(
                    compile_cmd_builder(source_path, binary_path),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    timeout=COMPILE_TIMEOUT,
                )
            except subprocess.TimeoutExpired:
                return {
                    "ok": False,
                    "stage": "compile",
                    "output": "Compilation timed out.",
                }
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

        if normalized_language == "java":
            run_cmd = [
                "java",
                "-cp",
                tmpdir,
                class_name,
            ] + program_args
        else:
            run_cmd = config["run_cmd"](source_path, binary_path) + program_args

        return _run_subprocess(
            run_cmd,
            input_text=input_text,
            timeout=RUN_TIMEOUT,
            extra_env=extra_env,
        )


def run_code(
    source_code: str,
    language: str = "c",
    input_text: str = "",
) -> Dict[str, str]:
    return _compile_and_run_code(source_code, language, input_text)


def run_c_code(source_code: str, input_text: str = "") -> Dict[str, str]:
    return _compile_and_run_code(source_code, "c", input_text)


def run_generator_and_solution(
    generator_code: str,
    solution_code: str,
    language: str = "c",
    seed: str | None = None,
) -> Dict[str, str]:
    if seed is None:
        seed = _make_generation_seed()

    generator_result = _compile_and_run_code(
        generator_code,
        language,
        program_args=[seed],
        extra_env={"CMS_GENERATION_SEED": seed},
    )

    if not generator_result["ok"]:
        return {
            "ok": False,
            "failed_part": "generator",
            "stage": generator_result["stage"],
            "output": generator_result["output"],
            "generated_input": "",
            "generated_output": "",
            "seed": seed,
        }

    generated_input = generator_result["output"]

    validation_result = _validate_generated_input(generated_input)
    if not validation_result["ok"]:
        return {
            "ok": False,
            "failed_part": "generator",
            "stage": validation_result["stage"],
            "output": validation_result["output"],
            "generated_input": generated_input,
            "generated_output": "",
            "seed": seed,
        }

    solution_result = _compile_and_run_code(solution_code, language, generated_input)

    if not solution_result["ok"]:
        if _solution_failure_looks_retryable(
            solution_result["output"],
            generated_input,
        ):
            return {
                "ok": False,
                "failed_part": "generator",
                "stage": "sanity",
                "output": (
                    "Generated input appears impractical for the reference "
                    "solution or preview environment. "
                    + solution_result["output"]
                ),
                "generated_input": generated_input,
                "generated_output": "",
                "seed": seed,
            }
        return {
            "ok": False,
            "failed_part": "solution",
            "stage": solution_result["stage"],
            "output": solution_result["output"],
            "generated_input": generated_input,
            "generated_output": "",
            "seed": seed,
        }

    output_validation_result = _validate_generated_output(solution_result["output"])
    if not output_validation_result["ok"]:
        return {
            "ok": False,
            "failed_part": "generator",
            "stage": output_validation_result["stage"],
            "output": output_validation_result["output"],
            "generated_input": generated_input,
            "generated_output": solution_result["output"],
            "seed": seed,
        }

    return {
        "ok": True,
        "failed_part": "",
        "stage": "done",
        "output": "",
        "generated_input": generated_input,
        "generated_output": solution_result["output"],
        "seed": seed,
    }


def run_generator_and_solution_multiple(
    generator_code: str,
    solution_code: str,
    num_examples: int,
    language: str = "c",
) -> Dict[str, object]:
    preview_rows: List[Dict[str, str]] = []
    seen_inputs = set()
    last_error = ""
    time_seed_fallback = (
        _generator_uses_wall_clock(generator_code, language)
        and not _generator_likely_uses_external_seed(generator_code, language)
    )

    for _ in range(num_examples):
        accepted = False

        for _attempt in range(MAX_UNIQUE_GENERATION_ATTEMPTS):
            if time_seed_fallback and _attempt > 0:
                time.sleep(TIME_BASED_GENERATOR_BACKOFF_SECONDS)

            seed = _make_generation_seed()
            run_result = run_generator_and_solution(
                generator_code,
                solution_code,
                language,
                seed=seed,
            )

            if not run_result["ok"]:
                stage = run_result.get("stage", "")
                if stage == "sanity":
                    last_error = run_result.get("output", "")
                    continue

                return {
                    "ok": False,
                    "failed_part": run_result.get("failed_part", ""),
                    "stage": stage,
                    "output": run_result.get("output", ""),
                    "preview_rows": preview_rows,
                }

            generated_input = run_result.get("generated_input", "")
            if generated_input in seen_inputs:
                last_error = "Generator kept producing duplicate inputs."
                continue

            seen_inputs.add(generated_input)
            preview_rows.append(
                {
                    "input": generated_input,
                    "output": run_result.get("generated_output", ""),
                    "seed": seed,
                }
            )
            accepted = True
            break

        if not accepted:
            return {
                "ok": False,
                "failed_part": "generator",
                "stage": "dedup",
                "output": last_error
                or "Could not generate enough unique valid inputs.",
                "preview_rows": preview_rows,
            }

    return {
        "ok": True,
        "failed_part": "",
        "stage": "done",
        "output": "",
        "preview_rows": preview_rows,
    }
