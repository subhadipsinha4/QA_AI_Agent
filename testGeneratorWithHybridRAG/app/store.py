from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Any

from qdrant_client import QdrantClient, models

from app.config import EMBEDDING_DIM, QDRANT_COLLECTION, QDRANT_LOCAL_PATH
from app.models import RetrievalChunk, SourceDocument


def db_connect():
    Path(QDRANT_LOCAL_PATH).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(Path(QDRANT_LOCAL_PATH).parent / "rag_metadata.sqlite3", timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.execute("PRAGMA foreign_keys=ON")
    return connection


@lru_cache(maxsize=1)
def qdrant_client() -> QdrantClient:
    Path(QDRANT_LOCAL_PATH).mkdir(parents=True, exist_ok=True)
    return QdrantClient(path=QDRANT_LOCAL_PATH)


def initialize_store() -> None:
    with db_connect() as connection:
        connection.executescript("""
            CREATE TABLE IF NOT EXISTS source_documents (
                source_id TEXT PRIMARY KEY, source_type TEXT NOT NULL, title TEXT NOT NULL,
                locator TEXT NOT NULL, content_hash TEXT NOT NULL, metadata TEXT NOT NULL DEFAULT '{}',
                is_local INTEGER NOT NULL DEFAULT 1, updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS rag_chunks (
                chunk_id TEXT PRIMARY KEY, source_id TEXT NOT NULL REFERENCES source_documents(source_id) ON DELETE CASCADE,
                source_type TEXT NOT NULL, title TEXT NOT NULL, content TEXT NOT NULL, locator TEXT NOT NULL,
                metadata TEXT NOT NULL DEFAULT '{}'
            );
            CREATE VIRTUAL TABLE IF NOT EXISTS rag_chunks_fts USING fts5(
                chunk_id UNINDEXED, source_id UNINDEXED, source_type UNINDEXED,
                title, content, locator UNINDEXED, metadata UNINDEXED, tokenize='unicode61'
            );
            CREATE TABLE IF NOT EXISTS ingestion_runs (
                run_id TEXT PRIMARY KEY, started_at TEXT NOT NULL, finished_at TEXT,
                status TEXT NOT NULL, documents_seen INTEGER NOT NULL DEFAULT 0,
                documents_changed INTEGER NOT NULL DEFAULT 0, chunks_written INTEGER NOT NULL DEFAULT 0,
                errors TEXT NOT NULL DEFAULT '[]', trigger_name TEXT NOT NULL DEFAULT 'hourly'
            );
        """)
    client = qdrant_client()
    if not client.collection_exists(QDRANT_COLLECTION):
        client.create_collection(collection_name=QDRANT_COLLECTION, vectors_config=models.VectorParams(size=EMBEDDING_DIM, distance=models.Distance.COSINE))
    for field in ("source_id", "source_type"):
        try:
            client.create_payload_index(collection_name=QDRANT_COLLECTION, field_name=field, field_schema=models.PayloadSchemaType.KEYWORD)
        except Exception:
            pass


def source_hash(source_id: str) -> str | None:
    with db_connect() as connection:
        row = connection.execute("SELECT content_hash FROM source_documents WHERE source_id=?", (source_id,)).fetchone()
        return row["content_hash"] if row else None


def _delete_vectors_for_source(source_id: str) -> None:
    qdrant_client().delete(collection_name=QDRANT_COLLECTION, points_selector=models.FilterSelector(
        filter=models.Filter(must=[models.FieldCondition(key="source_id", match=models.MatchValue(value=source_id))])
    ), wait=True)


def delete_source(source_id: str) -> None:
    _delete_vectors_for_source(source_id)
    with db_connect() as connection:
        connection.execute("DELETE FROM rag_chunks_fts WHERE source_id=?", (source_id,))
        connection.execute("DELETE FROM source_documents WHERE source_id=?", (source_id,))


def replace_source(document: SourceDocument, chunks: list[RetrievalChunk], vectors: list[list[float]]) -> None:
    _delete_vectors_for_source(document.source_id)
    now = datetime.now(timezone.utc).isoformat()
    with db_connect() as connection:
        connection.execute("DELETE FROM rag_chunks_fts WHERE source_id=?", (document.source_id,))
        connection.execute("DELETE FROM rag_chunks WHERE source_id=?", (document.source_id,))
        connection.execute("""INSERT INTO source_documents VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(source_id) DO UPDATE SET source_type=excluded.source_type, title=excluded.title,
            locator=excluded.locator, content_hash=excluded.content_hash, metadata=excluded.metadata,
            is_local=excluded.is_local, updated_at=excluded.updated_at""",
            (document.source_id, document.source_type, document.title, document.locator, document.content_hash,
             json.dumps(document.metadata), int(document.is_local), now))
        points = []
        for chunk, vector in zip(chunks, vectors):
            metadata = json.dumps(chunk.metadata)
            connection.execute("INSERT INTO rag_chunks VALUES (?, ?, ?, ?, ?, ?, ?)",
                (chunk.chunk_id, chunk.source_id, chunk.source_type, chunk.title, chunk.text, chunk.locator, metadata))
            connection.execute("INSERT INTO rag_chunks_fts VALUES (?, ?, ?, ?, ?, ?, ?)",
                (chunk.chunk_id, chunk.source_id, chunk.source_type, chunk.title, chunk.text, chunk.locator, metadata))
            points.append(models.PointStruct(id=chunk.chunk_id, vector=vector, payload={
                "chunk_id": chunk.chunk_id, "source_id": chunk.source_id, "source_type": chunk.source_type,
                "title": chunk.title, "content": chunk.text, "locator": chunk.locator, "metadata": chunk.metadata,
            }))
    if points:
        qdrant_client().upsert(collection_name=QDRANT_COLLECTION, points=points, wait=True)


def begin_run(trigger_name: str) -> str:
    run_id = str(uuid.uuid4())
    with db_connect() as connection:
        connection.execute("INSERT INTO ingestion_runs (run_id, started_at, status, trigger_name) VALUES (?, ?, 'running', ?)",
            (run_id, datetime.now(timezone.utc).isoformat(), trigger_name))
    return run_id


def acquire_ingestion_lock():
    connection = db_connect()
    try:
        connection.execute("CREATE TABLE IF NOT EXISTS app_locks (lock_id INTEGER PRIMARY KEY CHECK(lock_id=1), acquired_at TEXT NOT NULL)")
        connection.execute("INSERT INTO app_locks VALUES (1, ?) ON CONFLICT(lock_id) DO NOTHING", (datetime.now(timezone.utc).isoformat(),))
        if connection.total_changes == 0:
            connection.close()
            return None
        connection.commit()
        return connection
    except Exception:
        connection.close()
        raise


def release_ingestion_lock(connection) -> None:
    try:
        connection.execute("DELETE FROM app_locks WHERE lock_id=1")
        connection.commit()
    finally:
        connection.close()


def finish_run(run_id: str, status: str, documents_seen: int, documents_changed: int,
               chunks_written: int, errors: list[dict[str, str]]) -> None:
    with db_connect() as connection:
        connection.execute("UPDATE ingestion_runs SET finished_at=?, status=?, documents_seen=?, documents_changed=?, chunks_written=?, errors=? WHERE run_id=?",
            (datetime.now(timezone.utc).isoformat(), status, documents_seen, documents_changed, chunks_written,
             json.dumps(errors[:100]), run_id))


def delete_missing_local_sources(source_types: set[str], seen_source_ids: set[str]) -> int:
    if not source_types:
        return 0
    with db_connect() as connection:
        placeholders = ",".join("?" for _ in source_types)
        rows = connection.execute(f"SELECT source_id FROM source_documents WHERE is_local=1 AND source_type IN ({placeholders})", tuple(source_types)).fetchall()
    stale = [row["source_id"] for row in rows if row["source_id"] not in seen_source_ids]
    for source_id in stale:
        delete_source(source_id)
    return len(stale)


def delete_missing_jira_sources(seen_source_ids: set[str]) -> int:
    with db_connect() as connection:
        rows = connection.execute("SELECT source_id FROM source_documents WHERE is_local=0 AND source_type='jira'").fetchall()
    stale = [row["source_id"] for row in rows if row["source_id"] not in seen_source_ids]
    for source_id in stale:
        delete_source(source_id)
    return len(stale)


def _row_chunk(row, score: float = 0.0) -> RetrievalChunk:
    return RetrievalChunk(chunk_id=row["chunk_id"], source_id=row["source_id"], source_type=row["source_type"],
        title=row["title"], text=row["content"], locator=row["locator"],
        metadata=json.loads(row["metadata"] or "{}"), score=score)


def search_lexical(query: str, limit: int, source_types: list[str] | None = None) -> list[RetrievalChunk]:
    terms = [term for term in query.replace('"', ' ').split() if term]
    if not terms:
        return []
    fts_query = " OR ".join('"' + term.replace('"', '""') + '"' for term in terms)
    sql = "SELECT c.*, bm25(rag_chunks_fts) AS rank FROM rag_chunks_fts JOIN rag_chunks c USING(chunk_id) WHERE rag_chunks_fts MATCH ?"
    params: list[Any] = [fts_query]
    if source_types:
        sql += " AND c.source_type IN (" + ",".join("?" for _ in source_types) + ")"
        params.extend(source_types)
    sql += " ORDER BY rank LIMIT ?"
    params.append(limit)
    try:
        with db_connect() as connection:
            rows = connection.execute(sql, params).fetchall()
    except sqlite3.OperationalError:
        return []
    return [_row_chunk(row, 1.0 / (1.0 + abs(float(row["rank"] or 0)))) for row in rows]


def search_dense(vector: list[float], limit: int, source_types: list[str] | None = None) -> list[RetrievalChunk]:
    qdrant_filter = models.Filter(must=[models.FieldCondition(key="source_type", match=models.MatchAny(any=source_types))]) if source_types else None
    result = qdrant_client().query_points(collection_name=QDRANT_COLLECTION, query=vector, query_filter=qdrant_filter,
        limit=limit, with_payload=True)
    chunks = []
    for point in result.points:
        payload = point.payload or {}
        chunks.append(RetrievalChunk(chunk_id=str(payload.get("chunk_id", point.id)), source_id=str(payload.get("source_id", "")),
            source_type=str(payload.get("source_type", "")), title=str(payload.get("title", "")), text=str(payload.get("content", "")),
            locator=str(payload.get("locator", "")), metadata=payload.get("metadata") or {}, score=float(point.score or 0)))
    return chunks


def list_sources(limit: int = 10000) -> list[dict[str, Any]]:
    with db_connect() as connection:
        rows = connection.execute("""SELECT s.source_id, s.source_type, s.title, s.locator, s.updated_at,
            COUNT(c.chunk_id) AS chunks FROM source_documents s LEFT JOIN rag_chunks c USING(source_id)
            GROUP BY s.source_id ORDER BY s.updated_at DESC LIMIT ?""", (max(1, min(limit, 10000)),)).fetchall()
    return [dict(row) for row in rows]


def source_summary() -> dict[str, Any]:
    with db_connect() as connection:
        totals = connection.execute("SELECT COUNT(*) AS sources, COALESCE(SUM(chunks), 0) AS chunks FROM (SELECT s.source_id, COUNT(c.chunk_id) AS chunks FROM source_documents s LEFT JOIN rag_chunks c USING(source_id) GROUP BY s.source_id)").fetchone()
        rows = connection.execute("""SELECT s.source_type, COUNT(DISTINCT s.source_id) AS sources,
            COUNT(c.chunk_id) AS chunks FROM source_documents s LEFT JOIN rag_chunks c USING(source_id)
            GROUP BY s.source_type ORDER BY s.source_type""").fetchall()
    return {"sources": int(totals["sources"]), "chunks": int(totals["chunks"]),
            "by_type": {row["source_type"]: {"sources": int(row["sources"]), "chunks": int(row["chunks"])} for row in rows}}


def get_source_chunks(source_id: str, limit: int = 100) -> list[dict[str, Any]]:
    with db_connect() as connection:
        rows = connection.execute("SELECT chunk_id, source_id, source_type, title, content, locator, metadata FROM rag_chunks WHERE source_id=? ORDER BY rowid LIMIT ?",
            (source_id, max(1, min(limit, 500)))).fetchall()
    return [{**dict(row), "metadata": json.loads(row["metadata"] or "{}")} for row in rows]


def list_ingestion_runs(limit: int = 20) -> list[dict[str, Any]]:
    with db_connect() as connection:
        rows = connection.execute("SELECT * FROM ingestion_runs ORDER BY started_at DESC LIMIT ?", (limit,)).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["errors"] = json.loads(item["errors"] or "[]")
        result.append(item)
    return result
