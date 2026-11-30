from __future__ import annotations

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    question: str = Field(min_length=3, max_length=3000)
    source_types: list[str] | None = Field(default=None, max_length=12)


class ChatResponse(BaseModel):
    answer: str
    citations: list[dict]
    model: str

