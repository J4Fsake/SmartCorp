from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace
from collections.abc import Callable
from typing import List, Optional
from uuid import uuid4
import gc
import mimetypes

from app.core.config import get_settings
from app.schemas.qdrant_schema import DocumentRecord, PageRecord
from app.services.chunking_service import ChunkingService
from app.helpers.text_normalize import normalize_for_dense, normalize_for_sparse
from app.services.embedding_service import EmbeddingService
from app.services.pdf_page_batch import (
    extract_pdf_page_range,
    get_pdf_page_count,
)
from app.services.pdf_page_probe import (
    PageRoute,
    build_route_plan,
    group_parse_batches,
    probe_pages,
    resolve_parse_batch_size,
    route_counts,
)
from app.services.qdrant_service import QdrantService


class IngestionService:
    def __init__(
        self,
        chunking_service: ChunkingService,
        embedding_service: EmbeddingService,
        qdrant_service: QdrantService,
        verbose: bool = True,
    ):
        self.chunking_service = chunking_service
        self.embedding = embedding_service
        self.qdrant = qdrant_service
        self.verbose = verbose
        self.settings = get_settings()

    def _log_stage(self, stage_name: str, elapsed_ms: int) -> None:
        if self.verbose:
            print(f"[ingestion][stage] {stage_name}={elapsed_ms}ms")

    def _detect_mime_type(self, filename: str) -> str:
        mime_type, _ = mimetypes.guess_type(filename)
        return (mime_type or "application/octet-stream").lower()

    def _validate_input_stream(self, file_stream: BytesIO, filename: str) -> tuple[int, str]:
        if file_stream is None:
            raise ValueError("ingestion_file_not_found")

        file_stream.seek(0, 2)
        file_size = file_stream.tell()
        file_stream.seek(0)
        print(f"[ingestion][validate] filename={filename} size_bytes={file_size}")
        if file_size <= 0:
            raise ValueError("ingestion_file_empty")

        if file_size > int(self.settings.INGESTION_MAX_FILE_SIZE_BYTES):
            raise ValueError("ingestion_file_too_large")

        mime_type = self._detect_mime_type(filename)
        print(f"[ingestion][validate] filename={filename} mime_type={mime_type}")
        if mime_type not in self.settings.ingestion_allowed_mime_types:
            raise ValueError("ingestion_unsupported_format")

        return file_size, mime_type

    def _measure_stage(self, stage_name: str, fn):
        started_at = perf_counter()
        result = fn()
        elapsed_ms = int((perf_counter() - started_at) * 1000)
        self._log_stage(stage_name, elapsed_ms)
        return result, elapsed_ms

    def _collect_document_context(
        self,
        filename: str,
        file_size_bytes: int | None,
        elements: list,
        chunks: list,
        annotated_chunks: list[dict],
        correlation_id: str,
    ) -> dict:
        table_count = sum(1 for chunk in annotated_chunks if chunk.get("type") == "table")
        image_count = sum(1 for chunk in annotated_chunks if chunk.get("type") in {"image", "figure"})
        ocr_count = sum(1 for chunk in annotated_chunks if chunk.get("type") == "ocr")
        stage_counts = self._stage_counts(annotated_chunks)
        page_numbers = sorted({int(chunk.get("page") or 0) for chunk in annotated_chunks if chunk.get("page") is not None})
        payload_pages = [PageRecord(document_id="", page_number=int(page or 0)) for page in page_numbers]

        return {
            "correlation_id": correlation_id,
            "filename": filename,
            "file_size_bytes": file_size_bytes,
            "page_count": len(payload_pages),
            "element_count": len(elements),
            "chunk_count": len(chunks),
            "table_count": table_count,
            "image_count": image_count,
            "ocr_region_count": ocr_count,
            "stage_counts": stage_counts,
            "document_record": DocumentRecord(
                document_id="",
                filename=Path(filename).name,
                file_size_bytes=file_size_bytes,
                page_count=len(payload_pages),
                table_count=table_count,
                ocr_region_count=ocr_count,
                correlation_id=correlation_id,
            ).model_dump(mode="json"),
            "pages": [page.model_dump(mode="json") for page in payload_pages],
        }

    def _build_block_id(self, document_id: str, page_number: object, index: int, correlation_id: str) -> str:
        page_part = page_number if page_number is not None else "unknown"
        return f"{document_id}:{page_part}:{index}:{correlation_id[:8]}"

    def _annotate_chunks(
        self,
        all_chunks: list[dict],
        document_id: str,
        filename: str,
        effective_date_ts: int,
        upload_date: int,
        artifact_storage_enabled: bool,
        correlation_id: str,
        max_chunk_count: int,
    ) -> list[dict]:
        annotated_chunks: list[dict] = []
        for index, chunk in enumerate(all_chunks):
            if len(annotated_chunks) >= max_chunk_count:
                raise ValueError("ingestion_chunk_limit_exceeded")
            metadata = dict(chunk.get("metadata", {}) or {})
            original_content_raw = metadata.get("original_content")
            original_content: dict = {}
            if isinstance(original_content_raw, str):
                try:
                    import json

                    original_content = json.loads(original_content_raw)
                except Exception:
                    original_content = {}
            elif isinstance(original_content_raw, dict):
                original_content = original_content_raw

            page_number = original_content.get("page")
            source_type = chunk.get("source_type") or chunk.get("type") or "text"
            evidence_kind = chunk.get("evidence_kind") or source_type
            snippet = (chunk.get("text") or chunk.get("page_content") or "")[:500]

            file_url = chunk.get("file_url") or original_content.get("file_url")
            source_filename = chunk.get("source_filename") or original_content.get("source_filename") or Path(filename).name
            content_hash = chunk.get("content_hash") or original_content.get("content_hash") or original_content.get("source_hash")
            parent_id = chunk.get("parent_id")
            chunk_order = int(chunk.get("order", 0) or 0)
            chunk_id = chunk.get("chunk_id") or (f"{parent_id}:{chunk_order}" if parent_id else None)

            metadata.update(
                {
                    "correlation_id": correlation_id,
                    "document_id": document_id,
                    "block_id": self._build_block_id(document_id, page_number, index, correlation_id),
                    "chunk_index": index,
                    "page_number": page_number,
                    "allowed_roles": chunk.get("allowed_roles") or chunk.get("role_allowed") or [],
                    "source_type": source_type,
                    "evidence_kind": evidence_kind,
                    "snippet": snippet,
                    "table_count": original_content.get("table_count", 0),
                    "image_count": original_content.get("image_count", 0),
                    "source_hash": original_content.get("source_hash") or content_hash,
                    "content_hash": content_hash,
                    "bbox": original_content.get("bbox"),
                    "extraction_mode": "text_first",
                    "artifact_storage_enabled": artifact_storage_enabled,
                    "upload_date": upload_date,
                    "effective_date": effective_date_ts,
                    "file_url": file_url,
                    "source_filename": source_filename,
                    "parent_id": parent_id,
                    "order": chunk_order,
                    "chunk_id": chunk_id,
                }
            )
            if not artifact_storage_enabled:
                metadata["table_url"] = None
                metadata["image_url"] = None

            chunk["file_url"] = file_url
            chunk["parent_id"] = parent_id
            chunk["order"] = chunk_order
            chunk["chunk_id"] = chunk_id
            chunk["metadata"] = metadata
            annotated_chunks.append(chunk)

        return annotated_chunks

    def _compute_timing_summary(self, stage_timings: dict[str, int]) -> dict[str, int]:
        ordered = list(stage_timings.values())
        if not ordered:
            return {"p50_ms": 0, "p95_ms": 0, "p99_ms": 0, "total_ms": 0}

        sorted_timings = sorted(ordered)

        def percentile(values: list[int], pct: float) -> int:
            if not values:
                return 0
            idx = min(len(values) - 1, max(0, round((len(values) - 1) * pct)))
            return int(values[idx])

        return {
            "p50_ms": percentile(sorted_timings, 0.50),
            "p95_ms": percentile(sorted_timings, 0.95),
            "p99_ms": percentile(sorted_timings, 0.99),
            "total_ms": int(sum(ordered)),
        }

    def _stage_counts(self, annotated_chunks: list[dict]) -> dict[str, int]:
        counts = {"ocr_regions": 0, "table_regions": 0, "figure_regions": 0}
        for chunk in annotated_chunks:
            kind = str(chunk.get("type") or "").lower()
            if kind == "ocr":
                counts["ocr_regions"] += 1
            elif kind == "table":
                counts["table_regions"] += 1
            elif kind in {"image", "figure"}:
                counts["figure_regions"] += 1
        return counts

    def ingest_pdf(
        self,
        file_stream: BytesIO | str,
        filename: str | None = None,
        document_id: str | None = None,
        role_allowed: List[str] | None = None,
        effective_date: Optional[datetime] = None,
        correlation_id: Optional[str] = None,
        document_version_id: Optional[str] = None,
        on_progress: Callable[[str], None] | None = None,
    ):
        stage_timings: dict[str, int] = {}

        def _progress(stage: str) -> None:
            if on_progress is not None:
                on_progress(stage)
        correlation_id = correlation_id or uuid4().hex
        document_version_id = document_version_id or document_id

        if isinstance(file_stream, str):
            path = Path(file_stream)
            if filename is None:
                filename = path.name
            file_stream = BytesIO(path.read_bytes())

        if filename is None:
            raise ValueError("ingestion_file_not_found")
        if document_id is None:
            raise ValueError("document_id is required")
        if role_allowed is None:
            role_allowed = []

        file_size_bytes, _ = self._validate_input_stream(file_stream, filename)
        file_stream.seek(0)
        # v1: whole-file read for page count + pypdf slicing (see ADR-0009).
        pdf_bytes = file_stream.read()

        page_count = get_pdf_page_count(pdf_bytes)
        if page_count <= 0:
            raise ValueError("ingestion_empty_content")
        if page_count > int(self.settings.INGESTION_MAX_PAGE_COUNT):
            raise ValueError("ingestion_page_limit_exceeded")

        probes = probe_pages(pdf_bytes, settings=self.settings)
        routed_pages = build_route_plan(probes, self.settings)
        batch_size = resolve_parse_batch_size(
            settings=self.settings,
            page_count=page_count,
            file_size_bytes=file_size_bytes,
            routed_pages=routed_pages,
        )
        parse_batches = group_parse_batches(routed_pages, batch_size)
        counts = route_counts(routed_pages)
        strategy_per_batch = [batch.strategy for batch in parse_batches]

        if self.verbose:
            print(
                "[ingestion][route] "
                f"route_counts={counts} batch_count={len(parse_batches)} "
                f"strategy_per_batch={strategy_per_batch} batch_size={batch_size}"
            )

        all_elements: list = []
        extraction_counts = {"table_count": 0, "image_count": 0, "ocr_count": 0}
        parse_started_at = perf_counter()
        ocr_stage_ms = 0
        table_extract_stage_ms = 0

        # Phase A — parse: complete every route batch before chunk/embed begins.
        try:
            for batch_index, batch in enumerate(parse_batches, start=1):
                subset_stream = extract_pdf_page_range(pdf_bytes, batch.start, batch.end)
                batch_label = f"{filename}#pages-{batch.start + 1}-{batch.end}#route-{batch.route.value}"
                batch_started_at = perf_counter()
                partition_result = self.chunking_service.partition_document(
                    subset_stream,
                    filename=batch_label,
                    strategy=batch.strategy,
                    enable_ocr=batch.enable_ocr,
                    infer_tables=batch.infer_tables,
                )
                batch_elapsed_ms = int((perf_counter() - batch_started_at) * 1000)
                if batch.route == PageRoute.SCAN_OCR:
                    ocr_stage_ms += batch_elapsed_ms
                elif batch.route == PageRoute.TABLE_HI_RES:
                    table_extract_stage_ms += batch_elapsed_ms

                batch_elements = (
                    partition_result["elements"]
                    if isinstance(partition_result, dict)
                    else partition_result
                )
                self.chunking_service.offset_element_page_numbers(batch_elements, batch.start)
                all_elements.extend(batch_elements)
                if isinstance(partition_result, dict):
                    extraction_counts["table_count"] += int(partition_result.get("table_count", 0))
                    extraction_counts["image_count"] += int(partition_result.get("image_count", 0))
                    extraction_counts["ocr_count"] += int(partition_result.get("ocr_count", 0))
                _progress("extract")
        except Exception as exc:
            raise ValueError("ingestion_extraction_failed") from exc

        stage_timings["pdf_read_ms"] = int((perf_counter() - parse_started_at) * 1000)
        stage_timings["ocr_ms"] = ocr_stage_ms
        stage_timings["table_extract_ms"] = table_extract_stage_ms
        route_plan_summary = {
            "route_counts": counts,
            "batch_count": len(parse_batches),
            "strategy_per_batch": strategy_per_batch,
            "parse_batch_size": batch_size,
        }
        elements = all_elements

        if not elements:
            raise ValueError("ingestion_empty_content")

        # Phase B — chunk/embed/index: defer Qdrant upsert until all chunks are embedded.
        chunks, stage_timings["layout_ms"] = self._measure_stage(
            "layout_ms",
            lambda: self.chunking_service.create_chunks_by_title(elements),
        )
        _progress("chunk")

        processed_chunks, stage_timings["llm_ms"] = self._measure_stage(
            "llm_ms",
            lambda: self.chunking_service.summarise_chunks(
                chunks,
                document_id=document_id,
            ),
        )
        _progress("chunk")

        all_chunks, stage_timings["chunk_ms"] = self._measure_stage(
            "chunk_ms",
            lambda: self.chunking_service.split_chunks(processed_chunks),
        )
        _progress("chunk")
        if len(all_chunks) > int(self.settings.INGESTION_MAX_CHUNK_COUNT):
            raise ValueError("ingestion_chunk_limit_exceeded")

        upload_date = int(datetime.now(timezone.utc).timestamp())
        effective_date_ts = (
            int(effective_date.timestamp()) if effective_date is not None else upload_date
        )

        annotate_started_at = perf_counter()
        annotated_chunks = self._annotate_chunks(
            all_chunks=all_chunks,
            document_id=document_id,
            filename=filename,
            effective_date_ts=effective_date_ts,
            upload_date=upload_date,
            artifact_storage_enabled=self.settings.INGESTION_ENABLE_ARTIFACT_STORAGE,
            correlation_id=correlation_id,
            max_chunk_count=int(self.settings.INGESTION_MAX_CHUNK_COUNT),
        )
        stage_timings["provenance_ms"] = int((perf_counter() - annotate_started_at) * 1000)
        _progress("embed")

        dense_batch_size = max(1, int(self.settings.INGESTION_EMBED_BATCH_SIZE))
        upsert_batch_size = max(1, int(self.settings.INGESTION_UPSERT_BATCH_SIZE))
        sparse_batch_size = max(1, int(getattr(self.settings, "INGESTION_SPARSE_BATCH_SIZE", dense_batch_size)))

        all_points: list = []
        citations: list = []
        evidence: list = []

        embed_started_at = perf_counter()
        for batch_start in range(0, len(annotated_chunks), dense_batch_size):
            batch_chunks = annotated_chunks[batch_start:batch_start + dense_batch_size]
            texts = [chunk.get("text", "") for chunk in batch_chunks]
            dense_inputs = [normalize_for_dense(text) for text in texts]
            sparse_inputs = [normalize_for_sparse(text) for text in texts]
            dense_embeddings = self.embedding.embed_dense(dense_inputs, batch_size=dense_batch_size)
            sparse_embeddings = self.embedding.embed_sparse(sparse_inputs)
            for local_idx, chunk in enumerate(batch_chunks):
                sparse = sparse_embeddings[local_idx] if local_idx < len(sparse_embeddings) else SimpleNamespace(indices=[], values=[])
                sparse_indices = sparse.indices.tolist() if hasattr(sparse.indices, "tolist") else list(sparse.indices)
                sparse_values = sparse.values.tolist() if hasattr(sparse.values, "tolist") else list(sparse.values)
                all_points.append(
                    self.qdrant.build_point_from_chunk(
                        chunk,
                        document_id,
                        document_version_id,
                        dense_embeddings[local_idx],
                        sparse_indices,
                        sparse_values,
                        role_allowed,
                        upload_date=upload_date,
                        effective_date=effective_date_ts,
                    )
                )
                citations.append(
                    self.qdrant.build_citation_from_chunk(
                        chunk,
                        document_id=document_id,
                        document_version_id=document_version_id,
                        upload_date=upload_date,
                        effective_date=effective_date_ts,
                    )
                )
                evidence.append(
                    self.qdrant.build_evidence_from_chunk(
                        chunk,
                        document_id=document_id,
                        document_version_id=document_version_id,
                        upload_date=upload_date,
                        effective_date=effective_date_ts,
                    )
                )
            del texts, dense_embeddings, sparse_embeddings, batch_chunks
            gc.collect()
            _progress("embed")
        stage_timings["embedding_ms"] = int((perf_counter() - embed_started_at) * 1000)

        points_written = 0
        if all_points:
            _, db_write_ms = self._measure_stage(
                "db_write_ms",
                lambda: self.qdrant.upsert_points(all_points, batch_size=upsert_batch_size),
            )
            points_written = len(all_points)
            stage_timings["db_write_ms"] = db_write_ms
            _progress("index")
        del all_points
        gc.collect()

        try:
            persistence_result = self.qdrant.replace_document_citations_and_evidence(
                document_id=document_id,
                document_version_id=document_version_id,
                citations=citations,
                evidence=evidence,
            )
        except Exception as exc:
            raise ValueError("ingestion_citation_persistence_failed") from exc
        _progress("index")

        document_context = self._collect_document_context(
            filename=filename,
            file_size_bytes=file_size_bytes,
            elements=elements,
            chunks=chunks,
            annotated_chunks=annotated_chunks,
            correlation_id=correlation_id,
        )
        del all_chunks, processed_chunks, chunks, elements
        gc.collect()

        if self.verbose:
            print(f"Inserted {points_written} points")

        return {
            "correlation_id": correlation_id,
            "chunks": annotated_chunks,
            "citations": [citation.model_dump(mode="json") for citation in citations],
            "evidence": [evidence_item.model_dump(mode="json") for evidence_item in evidence],
            "citation_persistence": persistence_result,
            "document_context": document_context,
            "stage_timings": stage_timings,
            "stage_timing_summary": self._compute_timing_summary(stage_timings),
            "route_plan": route_plan_summary,
            "batch_config": {
                "embed_batch_size": dense_batch_size,
                "upsert_batch_size": upsert_batch_size,
                "point_count": points_written,
            },
        }
