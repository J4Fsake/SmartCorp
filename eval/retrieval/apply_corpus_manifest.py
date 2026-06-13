#!/usr/bin/env python3
"""Apply corpus_manifest.json document ID replacements to golden_retrieval.jsonl."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def _replace_ids(value: str, mapping: dict[str, str]) -> str:
    for old, new in mapping.items():
        value = value.replace(old, new)
    return value


def apply_manifest(*, golden_path: Path, manifest_path: Path, output_path: Path | None) -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    replace = manifest.get("replace") or {}
    if not isinstance(replace, dict) or not replace:
        raise ValueError("Manifest must include a non-empty 'replace' mapping.")

    updated_lines: list[str] = []
    updated_cases = 0
    for raw_line in golden_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line:
            continue
        payload = json.loads(line)
        original = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        payload["expected_document_ids"] = [
            _replace_ids(str(item), replace) for item in payload.get("expected_document_ids", [])
        ]
        payload["expected_chunk_ids"] = [
            _replace_ids(str(item), replace) for item in payload.get("expected_chunk_ids", [])
        ]
        if json.dumps(payload, ensure_ascii=False, sort_keys=True) != original:
            updated_cases += 1
        updated_lines.append(json.dumps(payload, ensure_ascii=False))

    target = output_path or golden_path
    target.write_text("\n".join(updated_lines) + "\n", encoding="utf-8")
    return {
        "golden_path": str(golden_path),
        "output_path": str(target),
        "replace_count": len(replace),
        "updated_cases": updated_cases,
        "case_count": len(updated_lines),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Sync golden set document IDs from corpus manifest.")
    parser.add_argument("--golden", type=Path, default=Path(__file__).with_name("golden_retrieval.jsonl"))
    parser.add_argument("--manifest", type=Path, default=Path(__file__).with_name("corpus_manifest.json"))
    parser.add_argument("--output", type=Path, default=None, help="Optional output path (defaults to in-place golden)")
    args = parser.parse_args()

    if not args.manifest.exists():
        print(
            json.dumps(
                {
                    "error": "manifest_missing",
                    "message": "Run export_corpus_manifest.py first to create corpus_manifest.json.",
                },
                indent=2,
            ),
            file=sys.stderr,
        )
        return 2

    summary = apply_manifest(
        golden_path=args.golden,
        manifest_path=args.manifest,
        output_path=args.output,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
