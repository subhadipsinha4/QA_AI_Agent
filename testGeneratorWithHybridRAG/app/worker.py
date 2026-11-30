from __future__ import annotations

import asyncio
import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.config import INGEST_INTERVAL_HOURS
from app.ingestion import run_ingestion
from app.main import _initialize_with_retry

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logger = logging.getLogger(__name__)


async def _run(trigger: str) -> None:
    try:
        result = await asyncio.to_thread(run_ingestion, trigger)
        logger.info("Ingestion complete: %s", result)
    except Exception as exc:
        logger.error("Ingestion run failed (%s)", type(exc).__name__)


async def main() -> None:
    await asyncio.to_thread(_initialize_with_retry)
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.add_job(
        _run,
        "interval",
        hours=INGEST_INTERVAL_HOURS,
        args=["hourly"],
        id="hourly-folder-and-jira-sync",
        max_instances=1,
        coalesce=True,
        misfire_grace_time=900,
    )
    scheduler.start()
    logger.info("Running initial ingestion, then every %s hour(s)", INGEST_INTERVAL_HOURS)
    await _run("startup")
    await asyncio.Event().wait()


if __name__ == "__main__":
    asyncio.run(main())
