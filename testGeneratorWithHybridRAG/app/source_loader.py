from __future__ import annotations

import csv
import hashlib
import json
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Iterator

import fitz
from openpyxl import load_workbook

from app.config import EXCLUDED_PARTS, MAX_FILE_BYTES, SOURCE_ROOT, SOURCE_TYPES
from app.models import SourceDocument

TEXT_SUFFIXES = {
    ".md", ".markdown", ".txt", ".rst", ".py", ".js", ".jsx", ".ts", ".tsx",
    ".java", ".kt", ".go", ".cs", ".rb", ".php", ".json", ".yaml", ".yml",
    ".toml", ".ini", ".cfg", ".properties", ".gradle", ".kts", ".html", ".htm", ".css", ".scss",
    ".xml", ".log", ".feature", ".sql", ".sh",
}
SECRET_NAMES = {".env", "credentials.json", "secrets.json", "id_rsa", "id_ed25519"}
LOCK_NAMES = {"package-lock.json", "pnpm-lock.yaml", "yarn.lock", "poetry.lock", "pipfile.lock", "cargo.lock"}
SECRET_ASSIGNMENT = re.compile(
    r"(?im)(\b[A-Z0-9_]*(?:API[_-]?KEY|API[_-]?TOKEN|ACCESS[_-]?TOKEN|AUTH[_-]?TOKEN|PASSWORD|SECRET|CLIENT[_-]?SECRET|AUTHORIZATION)\b\s*[:=]\s*)(['\"]?)([^\s'\"`,;]{10,})"
)
SECRET_LITERAL = re.compile(
    r"(?i)\b(?:gsk_[A-Za-z0-9_-]{16,}|sk-[A-Za-z0-9_-]{16,}|gh[pousr]_[A-Za-z0-9_]{20,}|github_pat_[A-Za-z0-9_]{20,}|xox[baprs]-[A-Za-z0-9-]{16,}|bearer\s+[A-Za-z0-9_.-]{16,})\b"
)


def _redact_secrets(text: str) -> str:
    text = SECRET_ASSIGNMENT.sub(r"\1\2[REDACTED]", text)
    return SECRET_LITERAL.sub("[REDACTED_SECRET]", text)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()


def _safe_meta(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _safe_meta(child) for key, child in value.items()}
    if isinstance(value, (list, tuple)):
        return [_safe_meta(child) for child in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)


def _document(
    source_id: str,
    source_type: str,
    title: str,
    text: str,
    locator: str,
    metadata: dict[str, Any] | None = None,
) -> SourceDocument | None:
    body = _redact_secrets(text).strip()
    if not body:
        return None
    meta = _safe_meta(metadata or {})
    digest = _digest(body + json.dumps(meta, sort_keys=True, ensure_ascii=False))
    return SourceDocument(
        source_id=source_id,
        source_type=source_type,
        title=title,
        text=body,
        locator=locator,
        content_hash=digest,
        metadata=meta,
        is_local=True,
    )


def _iter_files(root: Path) -> Iterator[Path]:
    if not root.is_dir():
        return
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if path.is_symlink():
            continue
        relative_parts = path.relative_to(root).parts
        if any(part in EXCLUDED_PARTS for part in relative_parts):
            continue
        if path.name.lower() in SECRET_NAMES or path.name.lower().startswith(".env"):
            continue
        if path.name.endswith(".rag-snapshot.json"):
            continue
        if path.name.lower() in LOCK_NAMES or path.name.lower().endswith(".min.js"):
            continue
        if path.suffix.lower() in {".pem", ".key", ".p12", ".pfx"}:
            continue
        if path.parent == root and path.name.lower() in {"readme.md", "readme.txt"}:
            continue
        try:
            if path.stat().st_size > MAX_FILE_BYTES:
                continue
        except OSError:
            continue
        if path.suffix.lower() in TEXT_SUFFIXES | {".pdf", ".csv", ".xlsx"}:
            yield path


def _git_root(path: Path, boundary: Path) -> Path | None:
    for parent in path.parents:
        if parent == boundary.parent:
            break
        if (parent / ".git").exists():
            return parent
        if parent == boundary:
            break
    return None


def _git_context(repo_root: Path) -> dict[str, str]:
    try:
        ref = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "--abbrev-ref", "HEAD"],
            check=True, capture_output=True, text=True, timeout=3,
        ).stdout.strip()
        commit = subprocess.run(
            ["git", "-C", str(repo_root), "rev-parse", "HEAD"],
            check=True, capture_output=True, text=True, timeout=3,
        ).stdout.strip()
        return {"repo": repo_root.name, "ref": ref, "commit_sha": commit}
    except (OSError, subprocess.SubprocessError):
        return {"repo": repo_root.name}


def _row_text(row: dict[str, Any]) -> str:
    return "\n".join(f"{key}: {value}" for key, value in row.items() if key and value is not None and str(value).strip())


def _test_case_id(row: dict[str, Any]) -> str:
    for key, value in row.items():
        if re.search(r"(^|\b)(test\s*case\s*id|case\s*id|test\s*id|issue\s*key)(\b|$)", str(key), re.I):
            if value:
                return str(value).strip()
    return ""


def _load_csv(path: Path, root: Path, source_type: str) -> Iterator[SourceDocument]:
    relative = path.relative_to(SOURCE_ROOT).as_posix()
    with path.open("r", encoding="utf-8-sig", errors="replace", newline="") as handle:
        reader = csv.DictReader(handle)
        for row_number, row in enumerate(reader, start=2):
            cleaned = {str(key).strip(): value for key, value in row.items() if key}
            text = _row_text(cleaned)
            case_id = _test_case_id(cleaned)
            locator = f"{relative}:row={row_number}"
            meta = {"file_path": relative, "row": row_number, "case_id": case_id, "sheet": "CSV"}
            doc = _document(f"{source_type}:{locator}", source_type, case_id or path.name, text, locator, meta)
            if doc:
                yield doc


def _load_xlsx(path: Path, root: Path, source_type: str) -> Iterator[SourceDocument]:
    relative = path.relative_to(SOURCE_ROOT).as_posix()
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        for sheet in workbook.worksheets:
            rows = sheet.iter_rows(values_only=True)
            headers = next(rows, None)
            if not headers:
                continue
            header_names = [str(value).strip() if value is not None else f"column_{i + 1}" for i, value in enumerate(headers)]
            for row_number, values in enumerate(rows, start=2):
                row = {header_names[i]: value for i, value in enumerate(values[:len(header_names)]) if value is not None}
                text = _row_text(row)
                case_id = _test_case_id(row)
                locator = f"{relative}:sheet={sheet.title}:row={row_number}"
                metadata = {"file_path": relative, "sheet": sheet.title, "row": row_number, "case_id": case_id}
                doc = _document(f"{source_type}:{locator}", source_type, case_id or path.name, text, locator, metadata)
                if doc:
                    yield doc
    finally:
        workbook.close()


def _load_pdf(path: Path, root: Path, source_type: str) -> Iterator[SourceDocument]:
    relative = path.relative_to(SOURCE_ROOT).as_posix()
    has_selectable_text = False
    with fitz.open(path) as pdf:
        for page_index, page in enumerate(pdf, start=1):
            text = page.get_text("text")
            has_selectable_text = has_selectable_text or bool(text.strip())
            locator = f"{relative}:page={page_index}"
            doc = _document(
                f"{source_type}:{locator}", source_type, path.name, text, locator,
                {"file_path": relative, "page": page_index},
            )
            if doc:
                yield doc
    if not has_selectable_text:
        raise ValueError("PDF has no selectable text; OCR is not enabled in this phase.")


def _load_junit(path: Path, root: Path) -> Iterator[SourceDocument]:
    relative = path.relative_to(SOURCE_ROOT).as_posix()
    try:
        tree = ET.parse(path)
    except (ET.ParseError, OSError):
        return
    for index, case in enumerate(tree.iter("testcase"), start=1):
        name = case.attrib.get("name", f"testcase-{index}")
        classname = case.attrib.get("classname", "")
        status_nodes = [child for child in list(case) if child.tag in {"failure", "error", "skipped"}]
        status = status_nodes[0].tag if status_nodes else "passed"
        detail = "\n".join(" ".join(node.itertext()).strip() for node in status_nodes)
        text = f"Test: {name}\nClass: {classname}\nStatus: {status}\nDuration: {case.attrib.get('time', '')}\n{detail}"
        locator = f"{relative}:testcase={name}"
        doc = _document(
            f"jenkins_result:{locator}", "jenkins_result", name, text, locator,
            {"file_path": relative, "test_name": name, "class_name": classname, "status": status},
        )
        if doc:
            yield doc


def _load_file(path: Path, root: Path, source_type: str) -> Iterator[SourceDocument]:
    suffix = path.suffix.lower()
    if suffix == ".csv":
        yield from _load_csv(path, root, "test_case" if source_type == "test_case" else source_type)
        return
    if suffix == ".xlsx":
        yield from _load_xlsx(path, root, "test_case" if source_type == "test_case" else source_type)
        return
    if suffix == ".pdf":
        yield from _load_pdf(path, root, source_type)
        return
    if suffix == ".xml" and source_type == "jenkins_result":
        yield from _load_junit(path, root)
        return

    relative = path.relative_to(SOURCE_ROOT).as_posix()
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
        if suffix == ".json":
            try:
                text = json.dumps(json.loads(text), ensure_ascii=False, indent=2)
            except json.JSONDecodeError:
                pass
    except OSError:
        return

    if source_type == "test_case" and suffix == ".csv":
        effective_type = "test_case"
    elif source_type in {"selenium_code", "playwright_code"} and suffix not in TEXT_SUFFIXES:
        return
    else:
        effective_type = source_type
    locator = relative
    doc = _document(
        f"{effective_type}:{locator}", effective_type, path.name, text, locator,
        {"file_path": relative, "extension": suffix},
    )
    if doc:
        yield doc


def load_local_documents() -> tuple[list[SourceDocument], set[str], dict[str, set[str]], list[dict[str, str]]]:
    documents: list[SourceDocument] = []
    scanned_types: set[str] = set()
    seen_by_type: dict[str, set[str]] = {}
    errors: list[dict[str, str]] = []
    git_contexts: dict[Path, dict[str, str]] = {}
    for folder, source_type in SOURCE_TYPES.items():
        root = SOURCE_ROOT / folder
        if not root.is_dir():
            continue
        scanned_types.add(source_type)
        seen = seen_by_type.setdefault(source_type, set())
        for path in _iter_files(root):
            try:
                for document in _load_file(path, root, source_type):
                    if source_type in {"selenium_code", "playwright_code"}:
                        repo_root = _git_root(path, root)
                        if repo_root:
                            if repo_root not in git_contexts:
                                git_contexts[repo_root] = _git_context(repo_root)
                            context = git_contexts[repo_root]
                            document.metadata.update(context)
                            document.content_hash = _digest(
                                document.text + json.dumps(document.metadata, sort_keys=True, ensure_ascii=False)
                            )
                            document.title = f"{context['repo']}: {document.title}"
                    documents.append(document)
                    seen.add(document.source_id)
            except Exception as exc:
                # Keep the rest of an ingestion run available if one file is malformed.
                errors.append({
                    "source": path.relative_to(SOURCE_ROOT).as_posix(),
                    "error": f"Parser failed ({type(exc).__name__}).",
                })
    return documents, scanned_types, seen_by_type, errors
