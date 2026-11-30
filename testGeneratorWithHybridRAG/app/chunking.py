from __future__ import annotations

import re
from dataclasses import dataclass

from app.embeddings import count_tokens, token_windows

CODE_BOUNDARY = re.compile(
    r"(?=^(?:export\s+)?(?:default\s+)?(?:async\s+)?(?:class|function|def|async\s+def)\b"
    r"|^(?:export\s+)?(?:const|let)\s+[\w$]+\s*=\s*(?:async\s*)?(?:\([^\n]*\)|[\w$]+)\s*=>"
    r"|^\s*(?:test|it|describe)\s*\()",
    re.MULTILINE,
)
SENTENCE_BOUNDARY = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\[])" )


@dataclass(slots=True)
class Chunk:
    text: str
    index: int


def _token_chunks(text: str, target: int, overlap: int) -> list[str]:
    return token_windows(text, target, overlap)


def _group_blocks(blocks: list[str], target: int, overlap: int) -> list[str]:
    output: list[str] = []
    current = ""
    for block in blocks:
        block = block.strip()
        if not block:
            continue
        if count_tokens(block) > target:
            if current:
                output.append(current.strip())
                current = ""
            parts = SENTENCE_BOUNDARY.split(block)
            for part in parts:
                if part.strip():
                    output.extend(_token_chunks(part, target, overlap))
            continue
        candidate = f"{current}\n\n{block}" if current else block
        if current and count_tokens(candidate) > target:
            output.append(current.strip())
            tail = _token_chunks(current, overlap, 0) if overlap else []
            current = tail[-1] if tail else ""
            candidate = f"{current}\n\n{block}" if current else block
        current = candidate
    if current.strip():
        output.append(current.strip())
    return [item for item in output if isinstance(item, str) and item.strip()]


def chunk_document(text: str, source_type: str, *, title: str = "") -> list[Chunk]:
    clean = text.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not clean:
        return []

    if source_type in {"selenium_code", "playwright_code"}:
        target, overlap = 400, 40
        starts = [match.start() for match in CODE_BOUNDARY.finditer(clean)]
        if starts and starts[0] != 0:
            starts.insert(0, 0)
        if not starts:
            blocks = [line for line in clean.splitlines() if line.strip()]
        else:
            starts.append(len(clean))
            blocks = [clean[starts[i]:starts[i + 1]].strip() for i in range(len(starts) - 1)]
    elif source_type == "jenkins_log":
        target, overlap = 350, 0
        lines = clean.splitlines()
        blocks, current = [], []
        failure = re.compile(r"\b(FAIL(?:ED)?|ERROR|Exception|AssertionError|TimeoutError)\b", re.I)
        for line in lines:
            if failure.search(line) and current:
                blocks.append("\n".join(current))
                current = current[-3:]
            current.append(line)
        if current:
            blocks.append("\n".join(current))
    elif source_type in {"test_case", "jenkins_result"}:
        target, overlap = 700, 0
        blocks = [clean]
    elif source_type.startswith("jira"):
        target, overlap = 500, 60
        blocks = re.split(r"\n(?=#{1,4}\s)|\n\s*\n", clean)
    else:
        target, overlap = 600, 80
        blocks = re.split(r"\n(?=#{1,6}\s)|\n\s*\n", clean)

    grouped = _group_blocks(blocks, target, overlap)
    if not grouped:
        grouped = _token_chunks(clean, target, overlap)

    output: list[Chunk] = []
    for index, value in enumerate(grouped):
        text_value = value.strip()
        if title and source_type in {"selenium_code", "playwright_code"}:
            text_value = f"Repository context: {title}\n\n{text_value}"
        output.append(Chunk(text=text_value, index=index))
    return output
