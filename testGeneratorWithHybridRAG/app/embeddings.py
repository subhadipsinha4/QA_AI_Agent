from __future__ import annotations

from functools import lru_cache
from typing import Sequence

from app.config import EMBEDDING_BATCH_SIZE, EMBEDDING_MODEL


@lru_cache(maxsize=1)
def _model():
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(EMBEDDING_MODEL)


def count_tokens(text: str) -> int:
    model = _model()
    return len(model.tokenizer.encode(text, add_special_tokens=False))


def token_windows(text: str, size: int, overlap: int) -> list[str]:
    """Split text by the embedding tokenizer while retaining exact source slices."""
    tokenizer = _model().tokenizer
    try:
        offsets = tokenizer(text, add_special_tokens=False, return_offsets_mapping=True)["offset_mapping"]
        step = max(1, size - min(overlap, size - 1))
        result: list[str] = []
        for start in range(0, len(offsets), step):
            end = min(start + size, len(offsets))
            if end <= start:
                break
            left = offsets[start][0]
            right = offsets[end - 1][1]
            if right > left:
                result.append(text[left:right].strip())
            if end == len(offsets):
                break
        return [piece for piece in result if piece]
    except (TypeError, KeyError, ValueError, NotImplementedError):
        words = text.split()
        step = max(1, size - min(overlap, size - 1))
        return [" ".join(words[start:start + size]) for start in range(0, len(words), step)]


def embed_texts(texts: Sequence[str]) -> list[list[float]]:
    if not texts:
        return []
    vectors = _model().encode(
        list(texts),
        normalize_embeddings=True,
        show_progress_bar=False,
        batch_size=EMBEDDING_BATCH_SIZE,
        convert_to_numpy=True,
    )
    return vectors.tolist()
