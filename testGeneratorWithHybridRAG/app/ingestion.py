from __future__ import annotations

import logging
import uuid
from typing import Any

from app.chunking import chunk_document
from app.embeddings import embed_texts
from app.models import RetrievalChunk, SourceDocument
from app.source_loader import load_local_documents
from app.store import (
    acquire_ingestion_lock, begin_run, delete_missing_local_sources, finish_run,
    initialize_store, release_ingestion_lock,
    replace_source, source_hash,
)

logger = logging.getLogger(__name__)


def _chunks_for(document: SourceDocument) -> list[RetrievalChunk]:
    pieces = chunk_document(document.text, document.source_type, title=document.title)
    chunks: list[RetrievalChunk] = []
    for piece in pieces:
        chunk_id = str(uuid.uuid5(uuid.NAMESPACE_URL, f"{document.source_id}:{piece.index}:{piece.text}"))
        metadata = {
            **document.metadata,
            "source_id": document.source_id,
            "source_type": document.source_type,
            "source_title": document.title,
            "locator": document.locator,
            "access_group": document.metadata.get("access_group", "company"),
            "chunk_index": piece.index,
        }
        chunks.append(RetrievalChunk(
            chunk_id=chunk_id,
            source_id=document.source_id,
            source_type=document.source_type,
            title=document.title,
            text=piece.text,
            locator=document.locator,
            metadata=metadata,
        ))
    return chunks


def run_ingestion(trigger_name: str = "hourly") -> dict[str, Any]:
    initialize_store()
    lock_connection = acquire_ingestion_lock()
    if lock_connection is None:
        return {"status": "already_running", "message": "An ingestion run is already active."}
    try:
        run_id = begin_run(trigger_name)
    except Exception:
        release_ingestion_lock(lock_connection)
        raise
    errors: list[dict[str, str]] = []
    changed = 0
    chunks_written = 0
    documents: list[SourceDocument] = []
    scanned_types: set[str] = set()
    seen_by_type: dict[str, set[str]] = {}
    seen_local_ids: set[str] = set()
    local_scan_completed = False

    try:
        documents, scanned_types, seen_by_type, loader_errors = load_local_documents()
        errors.extend(loader_errors)
        local_scan_completed = not loader_errors
    except Exception as exc:
        errors.append({"source": "local_files", "error": f"Local file scan failed ({type(exc).__name__})."})

    # Phase one reads Jira tickets from local Markdown files under jira_tickets/.

    seen_local_ids.update(source_id for ids in seen_by_type.values() for source_id in ids)
    prepared: list[tuple[SourceDocument, list[RetrievalChunk]]] = []
    for document in documents:
        try:
            if source_hash(document.source_id) == document.content_hash:
                continue
            chunks = _chunks_for(document)
            if document.source_type in {"selenium_code", "playwright_code"}:
                cursor = 0
                for chunk in chunks:
                    fragment = chunk.text.split("\n\n", 1)[-1]
                    start = document.text.find(fragment, cursor) if fragment else -1
                    if start < 0:
                        start = document.text.find(fragment) if fragment else -1
                    if start >= 0:
                        line_start = document.text.count("\n", 0, start) + 1
                        line_end = line_start + fragment.count("\n")
                        chunk.metadata["line_start"] = line_start
                        chunk.metadata["line_end"] = line_end
                        chunk.locator = f"{document.locator}:lines={line_start}-{line_end}"
                        chunk.metadata["locator"] = chunk.locator
                        cursor = start + len(fragment)
            prepared.append((document, chunks))
        except Exception as exc:
            errors.append({"source": document.source_id, "error": f"Document processing failed ({type(exc).__name__})."})
            logger.error("Failed to ingest %s (%s)", document.source_id, type(exc).__name__)

    try:
        all_texts = [chunk.text for _, chunks in prepared for chunk in chunks]
        all_vectors = embed_texts(all_texts)
    except Exception as exc:
        all_vectors = []
        for document, _ in prepared:
            errors.append({"source": document.source_id, "error": f"Embedding failed ({type(exc).__name__})."})
        prepared = []

    vector_index = 0
    for document, chunks in prepared:
        vectors = all_vectors[vector_index:vector_index + len(chunks)]
        vector_index += len(chunks)
        try:
            replace_source(document, chunks, vectors)
            changed += 1
            chunks_written += len(chunks)
        except Exception as exc:
            errors.append({"source": document.source_id, "error": f"Index update failed ({type(exc).__name__})."})
            logger.error("Index update failed for %s (%s)", document.source_id, type(exc).__name__)

    if local_scan_completed:
        try:
            removed = delete_missing_local_sources(scanned_types, seen_local_ids)
            if removed:
                logger.info("Removed %s stale local sources", removed)
        except Exception as exc:
            errors.append({"source": "local_reconciliation", "error": f"Local source reconciliation failed ({type(exc).__name__})."})

    status = "partial" if errors and changed else "error" if errors else "success"
    try:
        finish_run(run_id, status, len(documents), changed, chunks_written, errors)
        result = {
            "run_id": run_id,
            "status": status,
            "documents_seen": len(documents),
            "documents_changed": changed,
            "chunks_written": chunks_written,
            "errors": errors,
            "jira_enabled": False,
        }
        logger.info("Ingestion run finished: status=%s seen=%s changed=%s chunks=%s", status, len(documents), changed, chunks_written)
        return result
    finally:
        release_ingestion_lock(lock_connection)
