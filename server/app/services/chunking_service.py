import json
import os
import uuid
from contextlib import contextmanager
from threading import BoundedSemaphore
from typing import List, Optional
from unstructured.partition.pdf import partition_pdf
from unstructured.chunking.title import chunk_by_title

from functools import lru_cache

from app.core.config import get_settings
from app.core.prompt import SearchableDescriptionPrompts
from app.services.gemini_client import GeminiError, gemini_generate_content


_SETTINGS = get_settings()
_MODEL_CACHE_DIR = _SETTINGS.INGESTION_MODEL_CACHE_DIR
_EXTRACT_SEMAPHORE = BoundedSemaphore(max(1, _SETTINGS.INGESTION_MAX_LOCAL_CONCURRENCY))


@lru_cache(maxsize=1)
def _table_summary_prompt_prefix() -> str:
    return (
        "Create a concise searchable description for the following content. "
        "Preserve key entities, numbers, labels, and units. Keep output under 120 words."
    )


class ChunkingService:
    def __init__(self, client=None, min_element_length: int = 100, use_hard_max_length_characters: bool = True, verbose=True):
        self.client = client  # kept for backward compatibility; not used for summarisation
        self.min_element_length = min_element_length
        self.use_hard_max_length_characters = use_hard_max_length_characters
        self.split_character = '<<SPLIT>>'
        self.verbose = verbose
        self.model_cache_dir = _MODEL_CACHE_DIR

    def _build_asset_key(
        self,
        kind: str,
        chunk_index: int,
        asset_index: int,
        extension: str,
        document_id: Optional[str] = None,
    ) -> str:
        doc_part = str(document_id or "unknown-doc").strip() or "unknown-doc"
        safe_doc_part = doc_part.replace("/", "_")
        unique_suffix = uuid.uuid4().hex[:8]
        return f"{kind}/{safe_doc_part}/chunk_{chunk_index}_{asset_index}_{unique_suffix}.{extension}"

    @contextmanager
    def _extraction_guard(self):
        acquired = _EXTRACT_SEMAPHORE.acquire(timeout=max(1, _SETTINGS.INGESTION_SLOT_ACQUIRE_TIMEOUT_SECONDS))
        if not acquired:
            raise RuntimeError("ingestion extraction concurrency limit reached")
        try:
            yield
        finally:
            _EXTRACT_SEMAPHORE.release()

    def _partition_document(
        self,
        file_input,
        filename: str | None = None,
        *,
        strategy: str | None = None,
        enable_ocr: bool | None = None,
        infer_tables: bool | None = None,
    ):
        """Extract elements from PDF using unstructured"""
        label = filename or getattr(file_input, "name", "in-memory.pdf")
        if self.verbose:
            print(f"Partitioning document: {label}")

        infer_tables = (
            _SETTINGS.INGESTION_ENABLE_TABLE_EXTRACTION
            if infer_tables is None
            else infer_tables
        )
        extract_ocr = _SETTINGS.INGESTION_ENABLE_OCR if enable_ocr is None else enable_ocr
        extract_image_block_types = ["Image"] if extract_ocr else []
        ocr_languages = _SETTINGS.ingestion_ocr_languages

        if strategy is None:
            # Legacy fallback when callers do not pass per-batch overrides.
            strategy = "hi_res" if infer_tables else "fast"

        with self._extraction_guard():
            elements = partition_pdf(
                file=file_input,
                strategy=strategy,
                infer_table_structure=infer_tables,
                extract_image_block_types=extract_image_block_types,
                extract_image_block_to_payload=False,
                languages=ocr_languages,
            )

        table_count = sum(1 for element in elements if getattr(element, "category", None) == "Table")
        image_count = sum(1 for element in elements if getattr(element, "category", None) == "Image")
        ocr_count = sum(1 for element in elements if getattr(element, "category", None) == "OCRText")
        if self.verbose:
            print(
                f"Extraction counts: tables={table_count}, images={image_count}, ocr={ocr_count}"
            )

        for element in elements:
            if hasattr(element, "text"):
                element.text = (element.text or "") + self.split_character

        if self.verbose:
            print(f"Extracted {len(elements)} elements")

        return {
            "elements": elements,
            "table_count": table_count,
            "image_count": image_count,
            "ocr_count": ocr_count,
        }
    
    def _create_chunks_by_title(self, elements):
        """Create chunks using title-based strategy"""
        if self.verbose:
            print("Creating chunks by title...")
        
        filtered_elements = [
            el for el in elements 
            if el.category not in ("FigureCaption", "PageBreak", "Footer", "Header")
        ]

        for el in filtered_elements:
            if el.category in ("Table", "Image"):
                el.text = el.text or ""


        max_characters = 3000

        if not self.use_hard_max_length_characters:
            for el in filtered_elements:
                if len(el.text) > max_characters:
                    max_characters = len(el.text)
        
        
        chunks = chunk_by_title(
            filtered_elements,
            max_characters=max_characters,
            new_after_n_chars=2400,
            combine_text_under_n_chars=500
        )
        
        if self.verbose:
            print(f"Created {len(chunks)} chunks")

        return chunks
    


    def _separate_content_types(self, chunk):
        metadata = chunk.metadata.to_dict()

        content_data = {
            'text': chunk.text,
            'page_number': metadata.get('page_number'),
            'file_url': metadata.get('file_url') or metadata.get('filename') or metadata.get('source') or metadata.get('url'),
            'tables': [],
            'images': [],
            'types': ['text'],
            'table_count': 0,
            'image_count': 0,
            'ocr_count': 0,
        }
        
        if hasattr(chunk, 'metadata') and hasattr(chunk.metadata, 'orig_elements'):
            for element in chunk.metadata.orig_elements:
                element_type = type(element).__name__
                
                if element_type == 'Table':
                    content_data['types'].append('table')
                    content_data['table_count'] += 1
                    table_html = getattr(element.metadata, 'text_as_html', element.text)
                    if table_html:
                        content_data['tables'].append(str(table_html)[:2000])
                
                elif element_type == 'Image':
                    content_data['types'].append('image')
                    content_data['image_count'] += 1
                elif element_type == 'OCRText':
                    content_data['types'].append('ocr')
                    content_data['ocr_count'] += 1
        
        content_data['types'] = list(set(content_data['types']))
        return content_data


    def _create_ai_enhanced_summaries_batch(self, items: List[dict]) -> List[str]:
        if not items:
            return []

        prompt_lines = [_table_summary_prompt_prefix()]
        for idx, item in enumerate(items, start=1):
            text = item.get("text", "")
            tables = item.get("tables", [])
            images = item.get("images", [])
            prompt_text = SearchableDescriptionPrompts.build_prompt_text(text, tables, images)
            prompt_lines.append(f"\n### ITEM {idx}\n{prompt_text}")

        prompt_lines.append(
            "\nReturn strict JSON array with same length. "
            "Each entry must be: {\"summary\": \"...\"}."
        )

        prompt_text_full = "\n".join(prompt_lines)

        try:
            raw_text = gemini_generate_content(
                prompt=prompt_text_full,
                temperature=0.0,
            )
            # Strip markdown code fences if present
            raw_text = raw_text.strip()
            if raw_text.startswith("```"):
                raw_text = raw_text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()

            parsed = json.loads(raw_text)
            if not isinstance(parsed, list) or len(parsed) != len(items):
                raise ValueError("invalid summary batch output shape")
            output: List[str] = []
            for i, row in enumerate(parsed):
                if isinstance(row, dict) and isinstance(row.get("summary"), str):
                    output.append(row["summary"])
                else:
                    fallback = items[i].get("text", "")
                    output.append(fallback[:300])
            return output
        except Exception as e:
            print(f"AI summary batch failed: {e}")
            fallbacks: List[str] = []
            for item in items:
                text = item.get("text", "")
                tables = item.get("tables", [])
                images = item.get("images", [])
                summary = f"{text[:300]}..."
                if tables:
                    summary += f" [Contains {len(tables)} table(s)]"
                if images:
                    summary += f" [Contains {len(images)} image(s)]"
                fallbacks.append(summary)
            return fallbacks


    def _summarise_chunks(self, chunks, document_id: Optional[str] = None):
        if self.verbose:
            print('Summary Chunks...')

        documents = []
        summary_candidates: List[dict] = []
        summary_candidate_indexes: List[int] = []

        for i, chunk in enumerate(chunks):
            content_data = self._separate_content_types(chunk)

            should_call_llm = (
                (content_data['tables'] or content_data['image_count'])
                and len(content_data.get('text', '')) >= _SETTINGS.INGESTION_TABLE_SUMMARY_MIN_TEXT_CHARS
            )

            if should_call_llm and len(summary_candidates) < _SETTINGS.INGESTION_TABLE_SUMMARY_MAX_CALLS:
                summary_candidates.append({
                    "text": content_data['text'],
                    "tables": content_data['tables'],
                    "images": [],
                })
                summary_candidate_indexes.append(i)
                enhanced_content = None
            else:
                enhanced_content = content_data['text']

            block_source_type = 'table' if content_data['tables'] else ('figure' if content_data['image_count'] else ('ocr' if content_data['ocr_count'] else 'text'))
            doc = {
                "page_content": enhanced_content,
                "metadata": {
                    "original_content": json.dumps({
                        "type": content_data['types'],
                        "file_url": content_data['file_url'],
                        "page": content_data['page_number'],
                        "raw_text": content_data['text'],
                        "tables_html": content_data['tables'],
                        "images_base64": [],
                        "table_urls": [],
                        "image_urls": [],
                        "table_count": content_data['table_count'],
                        "image_count": content_data['image_count'],
                        "ocr_count": content_data['ocr_count'],
                        "source_type": block_source_type,
                        "confidence": 0.9 if content_data['tables'] or content_data['image_count'] or content_data['ocr_count'] else 1.0,
                        "source_hash": None,
                        "bbox": None,
                    })
                }
            }
            
            documents.append(doc)

        if summary_candidates:
            batch_size = max(1, _SETTINGS.INGESTION_TABLE_SUMMARY_BATCH_SIZE)
            offset = 0
            while offset < len(summary_candidates):
                batch = summary_candidates[offset:offset + batch_size]
                summaries = self._create_ai_enhanced_summaries_batch(batch)
                for j, summary in enumerate(summaries):
                    idx = summary_candidate_indexes[offset + j]
                    documents[idx]["page_content"] = summary
                offset += batch_size

        for doc in documents:
            if doc["page_content"] is None:
                original_content = json.loads(doc["metadata"]["original_content"])
                doc["page_content"] = original_content.get("raw_text", "")

        print(f"Processed {len(documents)} chunks")
        return documents


    def _split_chunk(self, processed_chunks):
        all_chunks = []
        for i in range (len(processed_chunks)):
            original_content = processed_chunks[i].get('metadata', {}).get('original_content', '{}')
            original_content = json.loads(original_content)
            page_content = processed_chunks[i].get('page_content', '')

            small_chunks = self._get_small_chunks(original_content, page_content)
            all_chunks.extend(small_chunks)

        return all_chunks


    def _get_small_chunks(self, original_content, page_content):
        small_chunks = []

        raw_text = original_content.get('raw_text', '')
        split_texts = [text.strip() for text in raw_text.split(self.split_character) if text.strip()]

        if not split_texts:
            return small_chunks

        split_texts = self._merge_short_texts(split_texts)

        page = int(original_content.get('page', 0) or 0)
        file_url = original_content.get('file_url')
        parent_id = str(uuid.uuid4())
        order = 0
        title = split_texts[0]
        table_html = original_content.get('tables_html', [])
        image_base64 = original_content.get('images_base64', [])
        table_urls = original_content.get('table_urls', [])
        image_urls = original_content.get('image_urls', [])

        for text in split_texts[1:]:
            chunk = {
                'title': title,
                'text': text,
                'type': 'text',
                'file_url': file_url,
                'page': page,
                'parent_id': parent_id,
                'order': order,
                'chunk_id': f"{parent_id}:{order}",
            }

            small_chunks.append(chunk)
            order += 1

        if table_html:
            chunk = {
                'title': title,
                'text': page_content,
                'type': 'table',
                'file_url': file_url,
                'page': page,
                'parent_id': parent_id,
                'order': order,
                'chunk_id': f"{parent_id}:{order}",
                'raw_table': table_html,
                'source_type': 'table',
                'evidence_kind': 'table',
                'confidence': 0.9,
            }
            if table_urls:
                chunk['table_url'] = table_urls[0]
            small_chunks.append(chunk)

        elif image_base64:
            chunk = {
                'title': title,
                'text': page_content,
                'type': 'image',
                'file_url': file_url,
                'page': page,
                'parent_id': parent_id,
                'order': order,
                'chunk_id': f"{parent_id}:{order}",
                'source_type': 'figure',
                'evidence_kind': 'figure',
                'confidence': 0.75,
            }
            if image_urls:
                chunk['image_url'] = image_urls[0]
            small_chunks.append(chunk)

        return small_chunks


    def _merge_short_texts(self, splited_texts):
        result = []

        for text in splited_texts:
            if len(text) < self.min_element_length and result:
                result[-1] += " " + text
            else:
                result.append(text)

        return result

    def offset_element_page_numbers(self, elements, offset: int) -> None:
        """Shift 1-based page_number metadata after physical subset extraction."""
        if offset <= 0:
            return
        for element in elements:
            metadata = getattr(element, "metadata", None)
            if metadata is None:
                continue
            page_number = getattr(metadata, "page_number", None)
            if page_number is not None:
                metadata.page_number = int(page_number) + offset

    def partition_document(
        self,
        file_input,
        filename: str | None = None,
        *,
        strategy: str | None = None,
        enable_ocr: bool | None = None,
        infer_tables: bool | None = None,
    ):
        return self._partition_document(
            file_input,
            filename=filename,
            strategy=strategy,
            enable_ocr=enable_ocr,
            infer_tables=infer_tables,
        )

    def create_chunks_by_title(self, elements):
        return self._create_chunks_by_title(elements)

    def summarise_chunks(self, chunks, document_id: Optional[str] = None):
        return self._summarise_chunks(chunks, document_id=document_id)

    def split_chunks(self, processed_chunks):
        return self._split_chunk(processed_chunks)

    def ingestion_pdf(self, file_path, document_id: str, role_allowed: List[str]):
        raise NotImplementedError(
            "ChunkingService no longer performs ingestion. "
            "Use IngestionService.ingest_pdf(...) instead."
        )
