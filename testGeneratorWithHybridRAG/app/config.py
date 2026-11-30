from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_ROOT / ".env", override=False)


def env_int(name: str, default: int, *, minimum: int = 1) -> int:
    try:
        return max(minimum, int(os.getenv(name, str(default))))
    except (TypeError, ValueError):
        return default


def env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "on"}


APP_NAME = "QA Assistance"
APP_ENV = os.getenv("APP_ENV", "development").strip().lower()
_source_root = Path(os.getenv("SOURCE_ROOT", str(PROJECT_ROOT))).expanduser()
SOURCE_ROOT = (_source_root if _source_root.is_absolute() else PROJECT_ROOT / _source_root).resolve()
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "BAAI/bge-m3").strip()
EMBEDDING_DIM = env_int("EMBEDDING_DIM", 1024)
QDRANT_COLLECTION = os.getenv("QDRANT_COLLECTION", "test_generator_hybrid_rag").strip()
QDRANT_LOCAL_PATH = os.getenv("QDRANT_LOCAL_PATH", str(PROJECT_ROOT / "data" / "qdrant")).strip()

LLM_PROVIDER = os.getenv("LLM_PROVIDER", "groq").strip().lower()
GROQ_API_KEY = os.getenv("GROQ_API_KEY", "").strip()
GROQ_MODEL = os.getenv("GROQ_MODEL", "").strip() or "openai/gpt-oss-120b"

JIRA_URL = os.getenv("JIRA_URL", "").strip().rstrip("/")
JIRA_EMAIL = os.getenv("JIRA_EMAIL", "").strip()
JIRA_API_TOKEN = os.getenv("JIRA_API_TOKEN", "").strip()
JIRA_JQL = os.getenv("JIRA_JQL", "").strip()
_jira_snapshot_dir = Path(os.getenv("JIRA_SNAPSHOT_DIR", str(PROJECT_ROOT / "jira_tickets" / "snapshots"))).expanduser()
JIRA_SNAPSHOT_DIR = (_jira_snapshot_dir if _jira_snapshot_dir.is_absolute() else PROJECT_ROOT / _jira_snapshot_dir).resolve()
JIRA_SYNC_ENABLED = env_bool(
    "JIRA_SYNC_ENABLED",
    bool(JIRA_URL and JIRA_EMAIL and JIRA_API_TOKEN and JIRA_JQL),
)
JIRA_FIELDS = [
    field.strip()
    for field in os.getenv(
        "JIRA_FIELDS",
        "summary,description,issuetype,project,status,labels,components,created,updated,resolution,priority,comment",
    ).split(",")
    if field.strip()
]

INGEST_INTERVAL_HOURS = env_int("INGEST_INTERVAL_HOURS", 1)
TOP_K_DENSE = env_int("TOP_K_DENSE", 30)
TOP_K_LEXICAL = env_int("TOP_K_LEXICAL", 30)
TOP_K_FINAL = env_int("TOP_K_FINAL", 8)
MAX_FILE_BYTES = env_int("MAX_FILE_BYTES", 15 * 1024 * 1024)
MAX_CONTEXT_CHARS = env_int("MAX_CONTEXT_CHARS", 42000)
EMBEDDING_BATCH_SIZE = env_int("EMBEDDING_BATCH_SIZE", 16)

SOURCE_TYPES = {
    "selenium_repo": "selenium_code",
    "playwright_repo": "playwright_code",
    "test_cases": "test_case",
    "jira_tickets": "jira_snapshot",
    "requirements": "requirement",
}

EXCLUDED_PARTS = {
    ".git", ".hg", ".svn", "node_modules", "bower_components", "vendor",
    ".venv", "venv", "__pycache__", "dist", "build", "coverage",
    "playwright-report", "test-results", "allure-report", "allure-results", "reports",
    "test-output", "screenshots", "videos", "downloads", ".next", ".idea", ".vscode",
}
