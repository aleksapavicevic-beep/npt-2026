#!/usr/bin/env python3

import os
import subprocess
import tempfile
from typing import Dict, List


def _compile_and_run_c_code(source_code: str, input_text: str = "") -> Dict[str, str]:
    with tempfile.TemporaryDirectory() as tmpdir:
        source_path = os.path.join(tmpdir, "main.c")
        binary_path = os.path.join(tmpdir, "main")

        with open(source_path, "w", encoding="utf-8") as f:
            f.write(source_code)

        try:
            compile_result = subprocess.run(
                ["gcc", source_path, "-O2", "-std=c11", "-o", binary_path],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=10,
            )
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

        try:
            run_result = subprocess.run(
                [binary_path],
                input=input_text,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                timeout=2,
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

        if run_result.returncode != 0:
            return {
                "ok": False,
                "stage": "run",
                "output": run_result.stderr,
            }

        return {
            "ok": True,
            "stage": "done",
            "output": run_result.stdout,
        }


def run_c_code(source_code: str, input_text: str = "") -> Dict[str, str]:
    return _compile_and_run_c_code(source_code, input_text)


def run_generator_and_solution(generator_code: str, solution_code: str) -> Dict[str, str]:
    generator_result = _compile_and_run_c_code(generator_code)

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

    solution_result = _compile_and_run_c_code(solution_code, generated_input)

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
) -> Dict[str, object]:
    preview_rows: List[Dict[str, str]] = []

    for _ in range(num_examples):
        run_result = run_generator_and_solution(generator_code, solution_code)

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