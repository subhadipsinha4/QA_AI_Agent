from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(slots=True)
class SourceDocument:
    source_id: str
    source_type: str
    title: str
    text: str
    locator: str
    content_hash: str
    metadata: dict[str, Any] = field(default_factory=dict)
    is_local: bool = True


@dataclass(slots=True)
class RetrievalChunk:
    chunk_id: str
    source_id: str
    source_type: str
    title: str
    text: str
    locator: str
    metadata: dict[str, Any]
    score: float = 0.0
