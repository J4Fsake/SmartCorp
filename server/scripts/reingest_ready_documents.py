#!/usr/bin/env python3
"""Re-ingest all documents with status=ready after Vietnamese normalization deploy.

Run from ``server`` with the project venv active:

    python scripts/reingest_ready_documents.py --dry-run
    python scripts/reingest_ready_documents.py --enqueue
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db.database import SessionLocal
from app.model.document import Document
from app.services.qdrant_service import delete_document_qdrant_payload
from app.services.reingest_metrics import get_reingest_metrics, log_reingest_pending_count
from app.tasks.ingestion_tasks import process_document_ingestion

logger = logging.getLogger(__name__)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Re-ingest all ready SmartCope documents.")
    parser.add_argument(
        "--enqueue",
        action="store_true",
        help="Delete prior Qdrant payload and enqueue ingestion for each ready document.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="List ready documents without deleting Qdrant data or enqueueing tasks.",
    )
    return parser.parse_args()


def _safe_console_text(value: str) -> str:
    encoding = getattr(sys.stdout, "encoding", None) or "utf-8"
    return value.encode(encoding, errors="backslashreplace").decode(encoding)


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    args = _parse_args()
    if not args.enqueue and not args.dry_run:
        print("Specify --dry-run or --enqueue", file=sys.stderr)
        return 2

    db = SessionLocal()
    try:
        metrics = log_reingest_pending_count(db)
        documents = (
            db.query(Document)
            .filter(Document.status == "ready", Document.deleted_at.is_(None))
            .order_by(Document.created_at.asc())
            .all()
        )
        print(
            "reingest_pending_count={pending} reingest_total_ready_count={total} "
            "reingest_completion_pct={pct}".format(
                pending=metrics["reingest_pending_count"],
                total=metrics["reingest_total_ready_count"],
                pct=metrics["reingest_completion_pct"],
            )
        )
        if not documents:
            print("No ready documents found.")
            return 0

        for document in documents:
            doc_id = str(document.id)
            if args.dry_run:
                filename = _safe_console_text(str(document.filename or ""))
                print(f"[dry-run] would re-ingest document_id={doc_id} filename={filename}")
                continue

            delete_document_qdrant_payload(doc_id)
            task = process_document_ingestion.delay(doc_id)
            print(f"enqueued document_id={doc_id} task_id={task.id}")

        if args.enqueue:
            remaining_metrics = get_reingest_metrics(db)
            print(
                "enqueue_complete reingest_pending_count={pending} "
                "reingest_completion_pct={pct}".format(
                    pending=remaining_metrics["reingest_pending_count"],
                    pct=remaining_metrics["reingest_completion_pct"],
                )
            )
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
