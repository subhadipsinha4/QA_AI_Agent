from __future__ import annotations

import logging
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

import asyncio
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi import BackgroundTasks, FastAPI, HTTPException, status
from fastapi.responses import FileResponse

from app.config import APP_ENV, APP_NAME, EMBEDDING_MODEL, GROQ_API_KEY, GROQ_MODEL, INGEST_INTERVAL_HOURS, LLM_PROVIDER
from app.ingestion import run_ingestion
from app.rag import answer_question
from app.schemas import ChatRequest, ChatResponse
from app.store import get_source_chunks, initialize_store, list_ingestion_runs, list_sources, source_summary

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger(__name__)
_manual_ingest_lock = threading.Lock()
STATIC_INDEX = Path(__file__).parent / "static" / "index.html"


def _initialize_with_retry() -> None:
    last_error: Exception | None = None
    for attempt in range(1, 31):
        try:
            initialize_store()
            return
        except Exception as exc:
            last_error = exc
            logger.warning("Initializing local search storage (%s/30)", attempt)
            time.sleep(2)
    raise RuntimeError("Could not initialize local SQLite and embedded Qdrant storage.") from last_error


@asynccontextmanager
async def lifespan(_: FastAPI):
    _initialize_with_retry()
    scheduler = AsyncIOScheduler(timezone="UTC")
    async def scheduled_ingestion(trigger: str = "hourly") -> None:
        try:
            result = await asyncio.to_thread(run_ingestion, trigger)
            logger.info("%s ingestion complete: %s", trigger, result)
        except Exception as exc:
            logger.error("Hourly ingestion failed (%s)", type(exc).__name__)
    scheduler.add_job(scheduled_ingestion, "interval", hours=INGEST_INTERVAL_HOURS,
                      id="hourly-folder-and-jira-sync", max_instances=1, coalesce=True,
                      misfire_grace_time=900)
    scheduler.start()
    asyncio.create_task(scheduled_ingestion("startup"))
    try:
        yield
    finally:
        scheduler.shutdown(wait=False)


app = FastAPI(
    title=APP_NAME,
    version="0.1.0",
    description="Private hybrid retrieval and cited-answer API for QA engineering knowledge.",
    lifespan=lifespan,
    docs_url=None if APP_ENV == "production" else "/docs",
    redoc_url=None if APP_ENV == "production" else "/redoc",
)


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "service": "test-generator-hybrid-rag"}


@app.get("/")
def home() -> FileResponse:
    return FileResponse(STATIC_INDEX)


@app.get("/api/v1/status")
def status_endpoint() -> dict:
    return {
        "name": APP_NAME,
        "environment": APP_ENV,
        "embedding_model": EMBEDDING_MODEL,
        "vector_database": "Qdrant",
        "metadata_and_lexical_database": "SQLite FTS5",
        "llm_provider": LLM_PROVIDER,
        "llm_model": GROQ_MODEL if LLM_PROVIDER == "groq" else "configured provider",
        "llm_configured": bool(GROQ_API_KEY),
        "jira_source": "local Markdown files in jira_tickets/",
    }


@app.post("/api/v1/chat", response_model=ChatResponse)
def chat(request: ChatRequest) -> dict:
    try:
        return answer_question(request.question.strip(), request.source_types)
    except RuntimeError as exc:
        message = str(exc)
        code = status.HTTP_503_SERVICE_UNAVAILABLE if "not configured" in message else status.HTTP_502_BAD_GATEWAY
        raise HTTPException(status_code=code, detail=message) from None


@app.get("/api/v1/sources")
def sources() -> dict:
    return {"sources": list_sources(), "summary": source_summary()}


@app.get("/api/v1/chunks")
def source_chunks(source_id: str, limit: int = 100) -> dict:
    chunks = get_source_chunks(source_id, limit)
    return {"source_id": source_id, "chunks": chunks}


@app.get("/api/v1/ingestion/runs")
def ingestion_runs() -> dict:
    return {"runs": list_ingestion_runs()}


def _run_manual_ingestion() -> None:
    if not _manual_ingest_lock.acquire(blocking=False):
        logger.info("Manual ingestion request skipped because one is already running in this API process")
        return
    try:
        run_ingestion("manual_api")
    except Exception as exc:
        logger.error("Manual ingestion request failed (%s)", type(exc).__name__)
    finally:
        _manual_ingest_lock.release()


@app.post("/api/v1/ingestion/run", status_code=status.HTTP_202_ACCEPTED)
def trigger_ingestion(background_tasks: BackgroundTasks) -> dict[str, str]:
    background_tasks.add_task(_run_manual_ingestion)
    return {"status": "accepted", "message": "An ingestion run was queued."}
