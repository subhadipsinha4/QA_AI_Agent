# Build a Test Generation Assistant with Advanced Hybrid RAG

## Objective

Design and build an end-to-end, multi-source Retrieval-Augmented Generation (RAG) system for QA engineers. The assistant should answer questions with citations grounded in our automation frameworks, test cases, requirements, Jira history, and build results.

The system will be deployed on a DigitalOcean machine or another company-approved VPS/private network.

## What I need from you

1. Recommend an open-source embedding model and an open-source vector database. Explain the tradeoffs and why they fit this use case.
2. Propose the system architecture, ingestion workflow, data model, and deployment plan.
3. Recommend chunk sizes and overlap for each source type. Explain how to preserve useful structure and citations.
4. Define consistent terminology, metadata, and file-naming conventions for the documents and test data.
5. Create clearly named folders for source data and QA artifacts so I can add files for ingestion.
6. Plan an hourly refresh for indexed data.
7. Treat event-driven ingestion of new or changed code, test cases, and other content as Phase 2.

## Primary use cases

The assistant should help QA engineers:

- Onboard and find answers across the company’s QA knowledge base.
- Understand and work with the Selenium and Playwright frameworks.
- Find existing test cases, test plans, and related Jira issues.
- Analyze test failures and flaky tests using Jenkins logs and results.
- Identify missing test coverage and propose test cases.
- Draft or review test plans and requirements traceability matrices (RTMs).
- Support bug triage, root-cause analysis (RCA), and framework-level coding questions.

Answers should cite their source and clearly say when the indexed material does not provide enough evidence. Generated test cases and analysis should be treated as suggestions until reviewed.

## Data sources

1. Selenium repository: https://github.com/subhadipsinha4/WEB
2. Playwright repository: https://github.com/subhadipsinha4/PlaywrightWithJS
3. Test cases in CSV and XLSX formats, including `testdata.csv`
4. Jira tickets and relevant bug history
5. Company PDF and Markdown documents
6. PRD, SRS, BRD, and FRD documents, primarily PDFs
7. Jenkins logs and test results

Figma designs, including ER diagrams, user guides, and wireframes, may be added in Phase 2.

## Jira integration

Use the Jira REST API with the Jira API key configured as a server-side secret. I will supply the JQL to select issues for ingestion. Preserve Jira issue keys, update timestamps, comments, and source links so answers can cite specific tickets. Do not put API keys in Markdown, source code, or Git.

Use the Groq API key for the configured LLM, also stored as a server-side secret. For deployment, explain how both credentials will be stored and rotated securely.

## Ingestion and delivery phases

### Phase 1: Folder-based ingestion

Create well-organized folders for the initial sources. I will place files and repository checkouts there. Design an initial full ingestion followed by an hourly scan that detects changed files and refreshes the index.

Include a way to report ingestion status and errors, and describe how users or services will query the indexed data.

### Phase 2: Automatic updates

Plan event-driven ingestion for new or changed repository code, test cases, Jira issues, and other sources. Include Figma content in this phase. The hourly scan can remain as a reconciliation mechanism.

## Coverage target

A current estimate suggests that test coverage may improve from 30–40% to 70–80% with RAG-assisted workflows. Treat these figures as targets to validate, not guaranteed outcomes. Explain how to measure coverage against requirements and verified test cases.

## Expected response

Present:

- The recommended embedding model and vector database, with tradeoffs.
- The proposed architecture and end-to-end ingestion and query flows.
- The ten-folder structure and what belongs in each folder.
- Chunking and overlap recommendations for each source type.
- Metadata, terminology, and naming conventions.
- Phase 1 and Phase 2 plans, including the hourly refresh.
- Deployment, security, and Jira integration considerations.
- A practical evaluation plan for answer quality, citations, and test coverage.
