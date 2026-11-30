# QA Assistance

Phase 1 local implementation of a private QA knowledge assistant.

The current consolidated delivery plan is in [plan.md](plan.md).

## Phase 1 MVP status

The implementation includes a FastAPI service, browser chat page, source inventory, indexed-text previews, folder parsers, BGE-M3 embeddings, embedded Qdrant vector search, SQLite FTS5 keyword search, cited answers, and hourly ingestion. Phase one reads Jira ticket Markdown files locally; it does not call Jira API or MCP.

## Run the local MVP

1. Install Python 3.11 or newer.
2. Create a virtual environment and install dependencies: `uv venv --python 3.11 .venv && uv pip install --python .venv/bin/python -r requirements.txt`.
3. Run the API, initial ingest, and hourly scheduler with `.venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8000`. Use one process because embedded Qdrant is an in-process local database.
4. Open `http://127.0.0.1:8000`. The first chat or ingestion downloads the embedding model and indexes available files; allow several minutes on first run.
5. Open the local page. No app token is required for phase one. The app starts an initial scan automatically, then scans hourly; use **Refresh sources** to trigger an extra scan. The question box unlocks after a successful ingestion run.

The left panel lists Selenium, Playwright, test cases, Jira ticket Markdown, and requirements/PRDs with indexed counts. Search the inventory and preview indexed text to confirm what retrieval can see. Put Jira tickets in Markdown under `jira_tickets/` (including `attachments/`). SharePoint is not connected in phase one.

Phase one is intended for local-only use and has no app-token prompt. Keep the LLM credential server-side in `.env`; do not expose the app beyond this machine without adding authentication.

SQLite metadata and lexical-search data are stored in `data/rag_metadata.sqlite3`; Qdrant vectors are stored in `data/qdrant/`. Back up both locations together. Do not run multiple API processes against the embedded vector store.

The authenticated API provides `POST /api/v1/chat`, `GET /api/v1/sources`, `GET /api/v1/chunks?source_id=...`, `GET /api/v1/ingestion/runs`, and `POST /api/v1/ingestion/run`. The service binds to localhost by default; expose it outside the host only through an HTTPS reverse proxy and company authentication controls.

The phase-one local app has no API authentication. It binds to localhost by default; do not expose it to a network until authentication and access controls are added. Rotate any reused credentials before production deployment.

## Goal

Answer QA and framework questions using the configured Selenium and Playwright repositories, test cases, Jira history, and requirements. Company documents and Jenkins exports are not in the current folder set. Answers should cite source file/line, test case ID, Jira key, or requirement locator and say when indexed sources do not support an answer.

## Recommended starting stack

- **Embedding model:** `BAAI/bge-m3` as the first model to evaluate. Its model card lists an MIT license, 1,024-dimensional dense vectors, an 8,192-token input limit, and dense, sparse, and multi-vector retrieval modes. Start with dense embeddings plus lexical retrieval; compare the model's sparse mode during evaluation. These capabilities fit the mix of prose, code identifiers, Jira keys, and test names in this knowledge base. [Model card](https://huggingface.co/BAAI/bge-m3)
- **Vector database:** self-hosted **Qdrant**. It is Apache-2.0 licensed and provides hybrid query fusion such as Reciprocal Rank Fusion (RRF); that is a practical fit for semantic questions and exact strings like `TC-1234`, `WEB-987`, method names, and error codes. [License](https://github.com/qdrant/qdrant/blob/master/LICENSE) · [Hybrid queries](https://qdrant.tech/documentation/hybrid-queries/)
- **Retrieval:** run dense semantic search and lexical/BM25 search in parallel, fetch roughly 30 candidates from each, fuse with default RRF, then optionally rerank the best 10–20. Tune these values with a QA evaluation set; they are starting points, not guarantees.
- **Generation:** keep the LLM behind a provider interface until privacy, hosting, latency, and cost constraints are known. For company data, use a deployment approved for that data and do not send restricted source text to an unapproved external model.
- **API and jobs:** a Python FastAPI service runs the hourly scheduler in the same process. SQLite FTS5 handles exact-term retrieval and metadata; embedded Qdrant stores vectors, so local testing needs no database servers.

The model recommendation is a baseline, not a claim that one model is best for your repositories. Build a small set of representative questions and compare retrieval quality before locking the model. If the machine is CPU-only, measure embedding throughput on the actual corpus before choosing its size; embedding can also run as a separate private service.

## Architecture and data flow

```text
Source folders ─┐
Git checkouts ──┼─> connectors/parsers ─> normalized documents ─> chunks + metadata
Jira JQL/API ───┤                                             └─> embeddings + lexical index
                                                                       │
                                                                       v
Chat UI ─> FastAPI ─> query parsing + access filters ─> embedded Qdrant + SQLite FTS5
                                                   └──> optional reranker ─> LLM
                                                                            └─> cited answer
```

1. Do an initial full load from the configured folders and read-only repository checkouts. Parse PDF/Markdown, CSV/XLSX, code, and Jira exports with source-specific adapters.
2. Normalize each source into a common record containing a stable document ID, source type, source locator, title, body, update/version data, access scope, and parser version.
3. Split into retrieval units using the rules below. Keep original source text and offsets/locators so every retrieved chunk can be cited.
4. Generate dense vectors and lexical indexes. Upsert by stable chunk ID so reruns are idempotent. Remove stale chunks when a source is deleted or replaced.
5. For a question, apply source and access filters, combine semantic and lexical candidates, rerank if enabled, and give the LLM only the highest-quality evidence within its context budget.
6. Return a concise answer with inline citations, source links/locators, and an explicit “not found in indexed sources” response when evidence is insufficient. Never present a generated test as an existing approved test case.

## Chunk size and overlap starting point

Count tokens using the selected embedding model's tokenizer. These are initial ranges for a pilot; preserve logical boundaries even when that means a chunk is outside the range.

| Source | Retrieval unit | Initial size | Overlap |
|---|---|---:|---:|
| Selenium/Playwright code | Function, method, or small class parsed with language-aware boundaries; prepend repo, file, symbol, and parent class context | 250–500 tokens | 0 by default; add at most 30–50 tokens only when a boundary loses necessary context |
| CSV/XLSX test cases | One test case/row, retaining ID, title, preconditions, steps, expected result, tags, and sheet/row locator | One complete case; often 100–400 tokens | 0; do not split a case across chunks |
| Jira issues | One issue summary/description/acceptance-criteria unit; comments as separate child units linked to the issue key | 250–600 tokens per unit | 0 between issues; long descriptions/comments may use 50–75 tokens |
| PRD/SRS/BRD/FRD requirements | Heading-aware section; keep tables and numbered requirements together | 500–800 tokens | 75–100 tokens, about 10–15% |
| Figma (Phase 2) | Frame/screen plus extracted text and design metadata; do not embed an image as if it were its own textual explanation | One frame/flow | 0 |

For prose, use **600 tokens with 80 tokens of overlap** as the first generic fallback. The per-source rules above are preferable. Avoid splitting code solely every N characters: a method or test-case row is a more useful evidence unit. Tune size and overlap by checking evidence recall, answer faithfulness, citation correctness, and duplicate retrieval on real questions.

## Source terminology and metadata

Keep names and identifiers consistent across all sources. Preserve the original value; normalize only for search fields.

- Use stable IDs: `TC-####` for test cases, the existing requirement ID for requirements, the Jira issue key as-is, and `job-name/build-number` for Jenkins runs. For repositories, record repository name, branch/tag, commit SHA, file path, and symbol/line range.
- Suggested shared fields: `source_type`, `source_id`, `title`, `project`, `component`, `feature`, `requirement_id`, `test_case_id`, `jira_key`, `repo`, `ref`, `commit_sha`, `file_path`, `symbol`, `sheet`, `row`, `build_id`, `failure_signature`, `updated_at`, `content_hash`, `access_group`, and `parser_version`.
- For test cases, use explicit labels such as **preconditions**, **steps**, **test data**, **expected result**, **actual result**, **environment**, **browser**, **test type**, and **requirement ID**. Avoid ambiguous headers such as `info`, `details`, or `result` when the field can be named precisely.
- Store source locators with every chunk: file plus page/heading, code path plus line/symbol, Jira key plus field/comment, spreadsheet plus sheet/row, or Jenkins job/build/stage/test. Citations should point to these locators.
- Keep generated test plans, RTMs, triage, and RCA outputs marked as drafts until reviewed and approved. Index an artifact only after approval, and preserve that status as metadata.

## Current intake folders

- Load the supplied repository checkouts and files on first run.
- Run a scheduled scan **once per hour** over configured folders and a Jira JQL sync. Compare content hashes/updated timestamps and reprocess only changed documents. Keep a run log, retry transient failures, and report failed files instead of silently dropping them.
- The Jira connector uses the user's Jira API key with the supplied JQL and agreed project scope. The API key must be configured server-side as a secret and must not be committed or logged.
- Keep Jira snapshots under `jira_tickets/snapshots` for auditability. Fetch only agreed fields and comments; do not mirror private attachments unless they are in scope.
- Expose a read-only chat/search API and authenticated ingestion status/admin endpoints. Example shape: `POST /api/v1/chat`, `GET /api/v1/sources`, `GET /api/v1/ingestion/runs`, and a protected `POST /api/v1/ingestion/run`.

## Phase 2: event-driven updates and Figma

Add GitHub/Jira webhooks or repository events for near-real-time incremental ingestion, plus a file watcher or object-storage events for new test data. Keep the hourly reconciliation as a safety net. Add Figma frame/text ingestion and any design-to-test mapping after the Phase 1 retrieval pipeline is working. Event handlers should enqueue the same idempotent ingestion jobs used by the hourly scheduler.

## Deployment and data protection

For a local single-process run, SQLite and embedded Qdrant avoid external services. The optional Compose file packages that same mode as one container. For multi-user production, use server-mode Qdrant and PostgreSQL (or an equivalent managed store), isolate them on a private network, and provide HTTPS, authentication, backups, and monitoring.

Exclude secrets, `.env` files, build output, dependency directories, and generated/vendor code from source ingestion. Configure both the Jira API key and LLM API key as server-side environment secrets or through the hosting provider's secret manager; do not place them in Markdown, source code, logs, or browser code. Preserve source-level access groups and filter retrieval by the user's permissions; otherwise citations could disclose Jira or repository content the user cannot access. Keep source files and indexes off public URLs and out of Git by default.

## Quality targets

Treat the stated **30–40% to 70–80% test coverage** change as a hypothesis to measure, not a result RAG can promise. Retrieval may help find missing coverage and draft candidate tests; actual coverage must be verified by requirement-to-test links and execution results.

Before rollout, assemble representative questions across code help, onboarding, test discovery, test failure analysis, Jira history, and requirements coverage. For each question, record expected evidence and an acceptable answer. Report retrieval recall, citation validity, groundedness, no-answer behavior, latency, and the percentage of requirements linked to verified tests. Have a QA reviewer approve generated tests and RTMs.

## Folder map (10 intake/work-product folders)

| Folder | Put here |
|---|---|
| `selenium_repo/` | Selenium repository checkout or source snapshot. Expected repo: [WEB](https://github.com/subhadipsinha4/WEB). |
| `playwright_repo/` | Playwright repository checkout or source snapshot. Expected repo: [PlaywrightWithJS](https://github.com/subhadipsinha4/PlaywrightWithJS). |
| `test_cases/` | CSV files in `csv/`, Excel files in `xlsx/`; keep IDs and column headings. |
| `jira_tickets/` | Jira tickets authored or exported as Markdown; keep issue key in filename/title and add the content under this folder or `attachments/`. |
| `requirements/` | PRD, SRS, BRD, and FRD documents in their matching subfolders. |

## Next inputs for implementation

1. Jira base URL, API-auth identity, JQL, fields/comments in scope, and project/access scope. Provide the actual Jira key only through secure configuration during setup.
2. Repository branch/tag or commit to index first, plus any private repo access method.
3. Approximate document/code size and expected concurrent chatbot users.
4. Approved LLM provider/model and company data/privacy rules. Provide the actual LLM key only through secure configuration during setup.
5. DigitalOcean/VPS CPU, memory, disk, GPU availability, and preferred authentication method.

## References

- [BAAI/bge-m3 model card](https://huggingface.co/BAAI/bge-m3)
- [Qdrant project license](https://github.com/qdrant/qdrant/blob/master/LICENSE)
- [Qdrant hybrid and multi-stage queries](https://qdrant.tech/documentation/hybrid-queries/)
- [Qdrant self-hosting security guidance](https://qdrant.tech/documentation/tutorials-operations/secure-qdrant/)
