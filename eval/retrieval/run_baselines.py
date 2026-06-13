#!/usr/bin/env python3
"""Run retrieval eval baselines for none|bge|cohere and write JSON reports."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path


DEFAULT_MODES = ("none", "bge", "cohere")


def _run_mode(
    *,
    mode: str,
    run_eval: Path,
    golden: Path,
    thresholds: Path,
    endpoint: str,
    role_tokens: str | None,
    top_k: int,
    timeout_seconds: float,
    output_dir: Path,
) -> dict:
    output_path = output_dir / f"{mode}.json"
    command = [
        sys.executable,
        str(run_eval),
        "--golden",
        str(golden),
        "--thresholds",
        str(thresholds),
        "--endpoint",
        endpoint,
        "--top-k",
        str(top_k),
        "--timeout-seconds",
        str(timeout_seconds),
        "--reranker",
        mode,
        "--output",
        str(output_path),
    ]
    if role_tokens:
        command.extend(["--role-tokens", role_tokens])

    env = os.environ.copy()
    env["RETRIEVAL_RERANKER"] = mode
    completed = subprocess.run(command, capture_output=True, text=True, env=env, check=False)
    report: dict
    if output_path.exists():
        report = json.loads(output_path.read_text(encoding="utf-8"))
    else:
        report = {
            "reranker": mode,
            "error": "eval_did_not_write_output",
            "stdout": completed.stdout[-4000:],
            "stderr": completed.stderr[-4000:],
        }

    report["exit_code"] = completed.returncode
    output_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Run retrieval baseline eval for all reranker modes.")
    parser.add_argument("--golden", type=Path, default=Path(__file__).with_name("golden_retrieval.jsonl"))
    parser.add_argument("--thresholds", type=Path, default=Path(__file__).with_name("thresholds.yaml"))
    parser.add_argument("--endpoint", default=os.getenv("RETRIEVAL_EVAL_ENDPOINT", "http://localhost:8000/api/retrieve"))
    parser.add_argument("--role-tokens", default=os.getenv("RETRIEVAL_EVAL_ROLE_TOKENS"))
    parser.add_argument("--top-k", type=int, default=10)
    parser.add_argument("--timeout-seconds", type=float, default=20.0)
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).with_name("results"))
    parser.add_argument("--modes", nargs="+", default=list(DEFAULT_MODES))
    args = parser.parse_args()

    args.output_dir.mkdir(parents=True, exist_ok=True)
    run_eval = Path(__file__).with_name("run_eval.py")

    reports: dict[str, dict] = {}
    exit_codes: list[int] = []
    for mode in args.modes:
        reports[mode] = _run_mode(
            mode=mode,
            run_eval=run_eval,
            golden=args.golden,
            thresholds=args.thresholds,
            endpoint=args.endpoint,
            role_tokens=args.role_tokens,
            top_k=args.top_k,
            timeout_seconds=args.timeout_seconds,
            output_dir=args.output_dir,
        )
        exit_codes.append(int(reports[mode].get("exit_code", 1)))

    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "endpoint": args.endpoint,
        "modes": args.modes,
        "reports": {
            mode: {
                "exit_code": reports[mode].get("exit_code"),
                "metrics": reports[mode].get("metrics"),
                "checks": reports[mode].get("checks"),
                "error_case_count": reports[mode].get("error_case_count"),
            }
            for mode in args.modes
        },
    }
    summary_path = args.output_dir / "baseline_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))

    return 0 if all(code == 0 for code in exit_codes) else 1


if __name__ == "__main__":
    raise SystemExit(main())
