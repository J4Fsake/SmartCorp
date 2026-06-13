#!/usr/bin/env python3
"""Export ready documents and sample chunk IDs from PostgreSQL for golden-set sync."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SERVER_ROOT = REPO_ROOT / "server"
if str(SERVER_ROOT) not in sys.path:
    sys.path.insert(0, str(SERVER_ROOT))

import yaml

from app.db.database import SessionLocal
from app.model.document import Document
from app.model.document_citation import DocumentCitation


def _load_slots(path: Path) -> dict[str, str]:
    with path.open("r", encoding="utf-8") as handle:
        payload = yaml.safe_load(handle) or {}
    slots = payload.get("slots") or {}
    ordered: list[tuple[str, str]] = []
    for slot_name, slot_info in slots.items():
        if not isinstance(slot_info, dict):
            continue
        template_id = str(slot_info.get("template_document_id", "")).strip()
        if template_id:
            ordered.append((slot_name, template_id))
    return dict(ordered)


def export_manifest(*, slots_path: Path, limit_per_doc: int) -> dict:
    slot_templates = _load_slots(slots_path)
    with SessionLocal() as session:
        documents = (
            session.query(Document)
            .filter(Document.deleted_at.is_(None), Document.status == "ready")
            .order_by(Document.created_at.asc())
            .limit(len(slot_templates))
            .all()
        )
        if not documents:
            raise RuntimeError("No ready documents found in PostgreSQL.")

        slot_names = list(slot_templates.keys())
        replace: dict[str, str] = {}
        slot_mapping: dict[str, dict] = {}

        for index, document in enumerate(documents):
            slot_name = slot_names[index % len(slot_names)]
            template_id = slot_templates[slot_name]
            doc_id = str(document.id)
            replace[template_id] = doc_id

            citation_rows = (
                session.query(DocumentCitation.chunk_id)
                .filter(DocumentCitation.document_id == document.id)
                .order_by(DocumentCitation.page_number.asc().nullslast(), DocumentCitation.chunk_id.asc())
                .limit(max(1, limit_per_doc))
                .all()
            )
            chunk_ids = [str(row[0] if isinstance(row, tuple) else row) for row in citation_rows]

            slot_mapping[slot_name] = {
                "template_document_id": template_id,
                "document_id": doc_id,
                "filename": str(document.filename),
                "sample_chunk_ids": chunk_ids,
            }

        return {
            "version": 1,
            "source": "export_corpus_manifest.py",
            "ready_document_count": len(documents),
            "replace": replace,
            "slot_mapping": slot_mapping,
        }


def main() -> int:
    parser = argparse.ArgumentParser(description="Export indexed corpus IDs for golden set sync.")
    parser.add_argument(
        "--slots",
        type=Path,
        default=Path(__file__).with_name("corpus_doc_slots.yaml"),
        help="Slot definition YAML",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=Path(__file__).with_name("corpus_manifest.json"),
        help="Output manifest JSON path",
    )
    parser.add_argument("--limit-chunks", type=int, default=3, help="Sample chunk IDs per document")
    args = parser.parse_args()

    manifest = export_manifest(slots_path=args.slots, limit_per_doc=args.limit_chunks)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"written": str(args.output), "replace_count": len(manifest["replace"])}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
