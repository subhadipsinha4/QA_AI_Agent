# Test Generator with Hybrid RAG: Delivery Plan

This is the current project plan. It contains no credentials. Local development uses existing Jira and Groq credentials in the ignored `.env`; production must use the hosting provider's secret manager or an equivalent server-side secret store.

## Goal

Build a private, cited QA assistant that answers from the configured Selenium and Playwright frameworks, test cases, Jira history, and requirements. Company documents and Jenkins inputs can be added in a later phase if they return to scope. It should support onboarding, framework questions, test discovery and drafting, failure analysis, flaky-test investigation, RTM assistance, bug triage, and RCA.

Generated test cases and analysis are suggestions until a QA reviewer approves them. Answers must cite the evidence used and say when the indexed sources do not support a conclusion.

## Implementation status

The Phase 1 code includes a FastAPI chat/API service, a browser chat page, local-file parsers, BGE-M3 embeddings, embedded Qdrant dense retrieval, SQLite FTS5 lexical search, citation responses, and an hourly scheduler inside the API process. The local run requires one API process because embedded Qdrant is not a shared multi-process server. Jira API and Jira MCP are out of scope for phase one: tickets are Markdown files in `jira_tickets/` and are ingested with the other local files.

Phase one is an unauthenticated localhost-only development app with no app token. Do not expose it to a network until authentication, employee identity, SSO, and source permissions are implemented.

## Proposed application architecture

```text
 Local folders / Git / Jira ──────────> connectors and parsers
                                               │
                                               v
                                  normalized documents + provenance
                                               │
                                 chunks + metadata + stable hashes
                                               │
                      BGE-M3 vectors + SQLite FTS5 lexical index
                                               │
 User ─> Chat UI ─> FastAPI ─> Qdrant local + SQLite hybrid retrieval
                ▲                      │
                │                      v
                └── cited answer <── LLM API

 Same API process ─> initial ingestion and hourly reconciliation
```

### Core services

- **Ingestion connectors:** scan local folders and repository checkouts; fetch Jira issues using the agreed JQL and a read-only Jira API identity; later, accept event notifications.
- **Parsers and normalizer:** process source formats into common documents with stable IDs, update/version data, access scope, and citation locators.
- **Embedding and indexing:** generate dense embeddings and lexical indexes, then upsert chunks into Qdrant using stable IDs so hourly runs are idempotent.
- **Retrieval and answer API:** FastAPI applies the user's access filters, runs semantic and lexical retrieval, optionally reranks evidence, invokes the configured LLM, and returns cited answers.
- **State and operations:** SQLite stores ingestion runs, source versions, and FTS5 lexical indexes. The API process runs the hourly scheduler; Qdrant local mode persists vectors on disk.
- **User interface:** a chat interface calls the same authenticated API used by other clients.

## Recommended initial technology choices

- **Embedding model:** evaluate `BAAI/bge-m3` first. Its model card lists an MIT license, 1,024-dimensional dense vectors, an 8,192-token input limit, and dense, sparse, and multi-vector modes. Begin with dense vectors plus lexical/BM25 retrieval and compare BGE-M3 sparse retrieval on a representative QA evaluation set. [Model card](https://huggingface.co/BAAI/bge-m3)
- **Vector database:** self-hosted Qdrant. It is Apache-2.0 licensed and supports hybrid retrieval and rank fusion. Keep it on a private network and configure authentication and transport protections before network access. [License](https://github.com/qdrant/qdrant/blob/master/LICENSE) · [Hybrid queries](https://qdrant.tech/documentation/hybrid-queries/) · [Self-hosting security](https://qdrant.tech/documentation/tutorials-operations/secure-qdrant/)
- **Application services:** Python FastAPI with an in-process hourly scheduler, SQLite FTS5, and embedded Qdrant. This local single-process profile needs no Docker or database server. For multi-user production, move to server-mode Qdrant and PostgreSQL (or another managed metadata store) and separate the ingestion worker.
- **LLM:** use a provider interface so the API can be configured for the LLM vendor/model approved by the company. The LLM API key is a server-side secret. Confirm the provider and data-handling requirements before enabling production use.

Treat these as starting recommendations. Confirm embedding throughput, answer latency, model privacy, and retrieval quality on the target machine and corpus before production sizing.

## Source folders

The current workspace has six intake folders. Requirement types remain subfolders of `requirements/`.

| Folder | Contents |
|---|---|
| `selenium_repo/` | Full Selenium repository checkout or source snapshot. Initial repo: [WEB](https://github.com/subhadipsinha4/WEB). |
| `playwright_repo/` | Full Playwright repository checkout or source snapshot. Initial repo: [PlaywrightWithJS](https://github.com/subhadipsinha4/PlaywrightWithJS). |
| `test_cases/` | CSV files in `csv/`, XLSX files in `xlsx/`. Preserve IDs, columns, sheets, and rows. |
| `jira_tickets/` | Jira ticket Markdown files; preserve issue key, update time, and source URL in the document where available. |
| `requirements/` | PRD, SRS, BRD, and FRD documents in matching subfolders. |

Do not overwrite the folder-level README guides when placing repository checkouts; use child directories such as `selenium_repo/WEB/` and `playwright_repo/PlaywrightWithJS/`. Exclude credentials, `.env` files, dependency directories, generated output, and build artifacts from ingestion. Keep company source files out of Git by default.

## Phase 1: initial load and hourly refresh

1. Load the initial repository snapshots and files from the source folders.
2. Ingest Jira ticket Markdown files from `jira_tickets/`; no Jira API, JQL, or MCP connection is used in phase one.
3. Normalize records and preserve precise source locators: repository path/symbol/lines, requirement page/heading, spreadsheet sheet/row, or Jira key/field/comment.
4. Apply source-aware chunking and create dense and lexical indexes.
5. Run an incremental scan **once per hour**. Compare stable IDs, hashes, and source update times; process only changed content, remove stale chunks when source items are deleted, retry transient failures, and record each run's status.
6. Serve an authenticated chat/search API with citations and ingestion-status endpoints. `GET /api/v1/sources` returns source records and summary counts; `GET /api/v1/chunks` exposes previews; `GET /api/v1/ingestion/runs` reports run history; and `POST /api/v1/ingestion/run` starts an additional scan.

Phase one does not connect to Jira API or Jira MCP. Put ticket content in Markdown under `jira_tickets/`; the normal local folder scanner indexes it. Revisit a Jira API connector as a separate later phase if needed.

## API key and secret handling

- The **Jira API key** will authenticate the Jira connector when it needs to fetch issue details selected by JQL.
- The **LLM API key** will authenticate the backend when it sends a permitted prompt and retrieved evidence to the chosen LLM provider.
- In the current single-process local setup, credentials are loaded server-side from `.env`; the browser never receives Jira or LLM keys. The authenticated Jira connection check calls the read-only current-user endpoint; ticket retrieval remains disabled without a JQL query.
- SharePoint/Graph ingestion is not implemented or configured in this workspace. Add an approved app registration and explicit site/library scope before enabling it.
- Do not place either key in `plan.md`, `README.md`, source code, Jira snapshots, logs, screenshots, or Git. Do not send keys in chat prompts as a substitute for secret configuration.
- At implementation/deployment time, configure keys as server-side environment secrets or the hosting provider's secret manager. Use separate least-privilege credentials, restrict service access, redact authorization headers from logs, and define a rotation/revocation procedure.
- Keep Jira and LLM keys separate by environment (development/staging/production) where practical. Never expose them to browser JavaScript or the end-user UI.

## Chunking and overlap starting points

Count tokens with the selected embedding model's tokenizer. Preserve logical units even where they fall outside these ranges.

| Source | Chunking rule | Starting size | Overlap |
|---|---|---:|---:|
| Selenium/Playwright code | Split by function, method, or small class; prepend repo, file, symbol, and parent-class context | 250–500 tokens | 0; add 30–50 tokens only if context is lost at a boundary |
| CSV/XLSX test cases | One full case/row with ID, title, preconditions, steps, test data, expected result, tags, and sheet/row locator | Usually 100–400 tokens | 0 |
| Jira issues | Issue summary/description/acceptance criteria together where practical; comments as linked child units | 250–600 tokens | 0 between issues; 50–75 for an oversized description/comment |
| PRD/SRS/BRD/FRD requirements | Heading-aware section; retain tables and numbered requirements | 500–800 tokens | 75–100 tokens |
| Figma (Phase 2) | One frame/screen with extracted text and design metadata | One frame/flow | 0 |

For prose without a suitable structure, start at **600 tokens with 80 tokens of overlap**. Tune using evidence recall, citation correctness, duplicate retrieval, and groundedness—not chunk size alone.

## Phase 2: event-based ingestion

Add GitHub events/webhooks, Jira webhooks, and file/object-storage notifications for near-real-time updates. Reuse the same idempotent ingestion jobs as Phase 1, with the hourly scan retained as a reconciliation process. Add Figma extraction after core retrieval works; image-only designs need text extraction/OCR or a vision-capable step before text RAG.

## Retrieval, citations, and quality

- Search dense semantic vectors and lexical/BM25 indexes in parallel; begin with around 30 candidates from each and fuse with RRF. Optionally rerank the top 10–20. Tune these values with an evaluation set.
- Store source identity, access group, timestamps, content hash, parser version, and source locator with each chunk. Apply permission filters before evidence reaches the LLM.
- Require answers to cite each meaningful claim. If evidence is missing or conflicting, say so and identify the limitation.
- Build a reviewed gold set of representative QA questions with expected evidence. Measure retrieval recall, citation validity, answer groundedness, no-answer behavior, and latency.
- Treat the estimated increase from 30–40% to 70–80% coverage as a target to validate. Measure actual coverage using requirements linked to verified test cases and execution results.

## Deployment sequence

1. **Design confirmation:** confirm sources, Jira JQL/API scope, LLM provider, privacy requirements, expected corpus size, users, and target machine.
2. **Ingestion foundation:** parsers, normalized schema, source locators, stable IDs, incremental indexing, run status, and hourly scheduler.
3. **Retrieval API:** hybrid search, filtering, citations, no-evidence behavior, and LLM integration using server-side secrets.
4. **QA evaluation:** compare retrieval/chunking settings and measure answer quality on reviewed examples.
5. **Private deployment:** start with a single process and persistent local data for testing. For company-wide use, deploy server-mode Qdrant and PostgreSQL on private networking, then add HTTPS, identity-aware access, backups, and monitoring.
6. **Phase 2:** event-driven ingestion, Figma support, and optional Jenkins log/result ingestion.

## Decisions needed before implementation

1. Jira base URL, API-auth account/identity, JQL, project scope, and fields/comments to fetch. Provide the actual API key only through the agreed secure configuration path during setup.
2. LLM vendor/model, approved data handling, and where its API key will be configured. Provide the actual key only through secure configuration during setup.
3. Repository refs/branches, initial data files, and access groups.
4. Expected corpus size, concurrent users, latency target, and DigitalOcean/VPS CPU, memory, storage, and GPU availability.
5. Authentication method for employees and success criteria for the pilot.
