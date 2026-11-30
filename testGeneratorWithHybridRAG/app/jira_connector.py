from __future__ import annotations

import hashlib
import json
import os
import re
from typing import Any
from urllib.parse import urlparse
from pathlib import Path

import httpx

from app.config import JIRA_API_TOKEN, JIRA_EMAIL, JIRA_FIELDS, JIRA_JQL, JIRA_SNAPSHOT_DIR, JIRA_URL
from app.models import SourceDocument
from app.source_loader import _redact_secrets


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, (str, int, float, bool)):
        return str(value)
    if isinstance(value, list):
        return "\n".join(part for part in (_text(item) for item in value) if part)
    if isinstance(value, dict):
        if value.get("type") == "text":
            return str(value.get("text", ""))
        if value.get("type") == "hardBreak":
            return "\n"
        content = value.get("content")
        if isinstance(content, list):
            separator = "\n" if value.get("type") in {"doc", "paragraph", "listItem", "heading"} else ""
            return separator.join(part for part in (_text(item) for item in content) if part)
        return str(value.get("displayName") or value.get("name") or value.get("value") or "")
    return ""


def _field_text(fields: dict[str, Any], key: str) -> str:
    value = fields.get(key)
    if key in {"issuetype", "project", "status", "resolution", "priority", "assignee", "reporter"} and isinstance(value, dict):
        return str(value.get("name") or value.get("displayName") or value.get("key") or "")
    if key in {"labels", "components"} and isinstance(value, list):
        return ", ".join(_text(item) for item in value if _text(item))
    return _text(value)


def _make_document(source_id: str, title: str, body: str, locator: str, metadata: dict[str, Any]) -> SourceDocument:
    digest = hashlib.sha256((body + json.dumps(metadata, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()
    return SourceDocument(
        source_id=source_id,
        source_type="jira",
        title=title,
        text=body.strip(),
        locator=locator,
        content_hash=digest,
        metadata=metadata,
        is_local=False,
    )


def _save_snapshot(issue_key: str, issue: dict[str, Any], comments: list[dict[str, Any]]) -> None:
    JIRA_SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True, mode=0o700)
    safe_key = re.sub(r"[^A-Za-z0-9_-]", "_", issue_key)
    target = JIRA_SNAPSHOT_DIR / f"{safe_key}.rag-snapshot.json"
    snapshot = dict(issue)
    fields = dict(snapshot.get("fields") or {})
    fields["comment"] = {"comments": comments, "total": len(comments)}
    snapshot["fields"] = fields
    snapshot["source_url"] = f"{JIRA_URL}/browse/{issue_key}"
    content = _redact_secrets(json.dumps(snapshot, ensure_ascii=False, indent=2))
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(content, encoding="utf-8")
    temporary.chmod(0o600)
    os.replace(temporary, target)


def jira_is_configured() -> bool:
    return bool(JIRA_URL and JIRA_EMAIL and JIRA_API_TOKEN and JIRA_JQL)


def check_jira_connection() -> dict[str, str | bool]:
    """Verify Jira credentials with a read-only current-user request; never return account details."""
    if not (JIRA_URL and JIRA_EMAIL and JIRA_API_TOKEN):
        return {"connected": False, "state": "not_configured", "message": "Jira URL, email, or API token is missing."}
    if urlparse(JIRA_URL).scheme.lower() != "https":
        return {"connected": False, "state": "invalid_url", "message": "Jira URL must use HTTPS."}
    try:
        response = httpx.get(
            f"{JIRA_URL}/rest/api/3/myself",
            auth=(JIRA_EMAIL, JIRA_API_TOKEN),
            headers={"Accept": "application/json"},
            timeout=15.0,
        )
    except httpx.TimeoutException:
        return {"connected": False, "state": "timeout", "message": "Jira did not respond before the connection check timed out."}
    except httpx.HTTPError:
        return {"connected": False, "state": "unreachable", "message": "Could not reach the configured Jira site."}
    if response.status_code == 401:
        return {"connected": False, "state": "invalid_credentials", "message": "Jira rejected the configured email/API token."}
    if response.status_code == 403:
        return {"connected": False, "state": "access_denied", "message": "Jira authenticated the request but denied access."}
    if response.is_success:
        return {"connected": True, "state": "connected", "message": "Jira authentication succeeded."}
    return {"connected": False, "state": "http_error", "message": f"Jira returned HTTP {response.status_code}."}


def fetch_jira_documents() -> list[SourceDocument]:
    """Fetch issues selected by JQL from Jira Cloud using the configured API token."""
    if not jira_is_configured():
        return []
    if urlparse(JIRA_URL).scheme.lower() != "https":
        raise RuntimeError("Jira must be configured with an HTTPS base URL.")

    endpoint = f"{JIRA_URL}/rest/api/3/search/jql"
    documents: list[SourceDocument] = []
    next_page_token: str | None = None
    seen_tokens: set[str] = set()
    with httpx.Client(auth=(JIRA_EMAIL, JIRA_API_TOKEN), timeout=45.0) as client:
        while True:
            payload: dict[str, Any] = {
                "jql": JIRA_JQL,
                "fields": JIRA_FIELDS,
                "maxResults": 100,
            }
            if next_page_token:
                payload["nextPageToken"] = next_page_token
            response = client.post(endpoint, json=payload, headers={"Accept": "application/json"})
            if response.status_code in {401, 403}:
                raise RuntimeError("Jira authentication failed or the configured account lacks issue access.")
            response.raise_for_status()
            page = response.json()
            for issue in page.get("issues", []):
                key = str(issue.get("key", "")).strip()
                if not key:
                    continue
                fields = issue.get("fields") or {}
                summary = _field_text(fields, "summary") or key
                project = _field_text(fields, "project")
                issue_type = _field_text(fields, "issuetype")
                section_names = [
                    ("Issue key", key), ("Project", project), ("Issue type", issue_type),
                    ("Status", _field_text(fields, "status")), ("Priority", _field_text(fields, "priority")),
                    ("Components", _field_text(fields, "components")), ("Labels", _field_text(fields, "labels")),
                    ("Created", _field_text(fields, "created")), ("Updated", _field_text(fields, "updated")),
                    ("Resolution", _field_text(fields, "resolution")), ("Summary", summary),
                    ("Description", _field_text(fields, "description")),
                ]
                body = "\n\n".join(f"{name}: {value}" for name, value in section_names if value)
                issue_url = f"{JIRA_URL}/browse/{key}"
                metadata = {
                    "jira_key": key,
                    "project": project,
                    "issue_type": issue_type,
                    "status": _field_text(fields, "status"),
                    "updated_at": _field_text(fields, "updated"),
                    "url": issue_url,
                    "access_group": "company",
                }
                documents.append(_make_document(f"jira:{key}", f"{key}: {summary}", body, issue_url, metadata))

                comment_field = fields.get("comment") or {}
                comments = list(comment_field.get("comments", [])) if isinstance(comment_field, dict) else []
                if isinstance(comment_field, dict):
                    total_comments = int(comment_field.get("total", len(comments)) or len(comments))
                    start_at = int(comment_field.get("startAt", 0) or 0) + len(comments)
                    while start_at < total_comments:
                        comment_response = client.get(
                            f"{JIRA_URL}/rest/api/3/issue/{key}/comment",
                            params={"startAt": start_at, "maxResults": 100},
                            headers={"Accept": "application/json"},
                        )
                        comment_response.raise_for_status()
                        comment_page = comment_response.json()
                        page_comments = comment_page.get("comments", [])
                        if not page_comments:
                            break
                        comments.extend(page_comments)
                        start_at += len(page_comments)
                        total_comments = int(comment_page.get("total", total_comments) or total_comments)
                try:
                    _save_snapshot(key, issue, comments)
                except OSError:
                    # Jira indexing should continue even if the optional local audit snapshot cannot be written.
                    pass
                for comment in comments:
                    comment_id = str(comment.get("id", ""))
                    comment_body = _text(comment.get("body"))
                    if not comment_id or not comment_body.strip():
                        continue
                    author = (comment.get("author") or {}).get("displayName", "")
                    comment_updated = comment.get("updated") or comment.get("created") or ""
                    comment_text = f"Jira issue: {key}\nSummary: {summary}\nComment author: {author}\nComment updated: {comment_updated}\n\n{comment_body}"
                    comment_url = f"{issue_url}?focusedCommentId={comment_id}"
                    documents.append(_make_document(
                        f"jira:{key}:comment:{comment_id}", f"{key} comment", comment_text, comment_url,
                        {**metadata, "comment_id": comment_id, "comment_author": author},
                    ))

            token = page.get("nextPageToken")
            if not token or token in seen_tokens:
                break
            seen_tokens.add(token)
            next_page_token = token
    return documents
