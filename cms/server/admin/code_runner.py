#!/usr/bin/env python3

import os
import re
import subprocess
import tempfile
from typing import Dict, List


COMPILE_TIMEOUT = 10
RUN_TIMEOUT = 2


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


def _run_subprocess(
    command: List[str],
    input_text: str = "",
    timeout: int = RUN_TIMEOUT,
) -> Dict[str, str]:
    try:
        result = subprocess.run(
            command,
            input=input_text,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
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
) -> Dict[str, str]:
    normalized_language = _normalize_language(language)

    if normalized_language not in LANGUAGE_CONFIG:
        return {
            "ok": False,
            "stage": "config",
            "output": f"Unsupported language: {language}",
        }

    config = LANGUAGE_CONFIG[normalized_language]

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
            ]
        else:
            run_cmd = config["run_cmd"](source_path, binary_path)

        return _run_subprocess(run_cmd, input_text=input_text, timeout=RUN_TIMEOUT)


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
) -> Dict[str, str]:
    generator_result = _compile_and_run_code(generator_code, language)

    if not generator_result["ok"]:
        return {
            "ok": False,
            "failed_part": "generator",
            "stage": generator_result["stage"],
            "output": generator_result["output"],
            "generated_input": "",
            "generated_output": "",
        }

    generated_input = generator_result["output"]

    solution_result = _compile_and_run_code(solution_code, language, generated_input)

    if not solution_result["ok"]:
        return {
            "ok": False,
            "failed_part": "solution",
            "stage": solution_result["stage"],
            "output": solution_result["output"],
            "generated_input": generated_input,
            "generated_output": "",
        }

    return {
        "ok": True,
        "failed_part": "",
        "stage": "done",
        "output": "",
        "generated_input": generated_input,
        "generated_output": solution_result["output"],
    }


def run_generator_and_solution_multiple(
    generator_code: str,
    solution_code: str,
    num_examples: int,
    language: str = "c",
) -> Dict[str, object]:
    preview_rows: List[Dict[str, str]] = []

    for _ in range(num_examples):
        run_result = run_generator_and_solution(
            generator_code,
            solution_code,
            language,
        )

        if not run_result["ok"]:
            return {
                "ok": False,
                "failed_part": run_result.get("failed_part", ""),
                "stage": run_result.get("stage", ""),
                "output": run_result.get("output", ""),
                "preview_rows": preview_rows,
            }

        preview_rows.append({
            "input": run_result.get("generated_input", ""),
            "output": run_result.get("generated_output", ""),
        })

    return {
        "ok": True,
        "failed_part": "",
        "stage": "done",
        "output": "",
        "preview_rows": preview_rows,
    }
