<a name="top"></a>
<h1 align="center"><img src="docs/assets/aidflow.svg" width="100%" alt="AidFlow AI"></h1>

<p align="center"><strong>Find a scheme. Know what to bring. Follow up with confidence.</strong></p>
<p align="center">AidFlow helps people in India check welfare scheme requirements, prepare documents and follow an application after submitting it through the official portal.</p>

<p align="center">
  <a href="https://aidflow.navanit.xyz"><strong>Live demo ↗</strong></a> ·
  <a href="#features">Features</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#getting-started">Getting started</a>
</p>

<p align="center">
  <img alt="React 19" src="https://img.shields.io/badge/React-19-30314b?logo=react">
  <img alt="FastAPI on Python 3.12" src="https://img.shields.io/badge/FastAPI-Python%203.12-30314b?logo=fastapi">
  <img alt="Supabase PostgreSQL" src="https://img.shields.io/badge/Supabase-PostgreSQL-30314b?logo=supabase">
  <a href="https://github.com/Navanit48/aidflow-ai/actions/workflows/ci.yml"><img alt="CI checks include pytest and Vite" src="https://img.shields.io/badge/CI-pytest%20%2B%20Vite-6356bc?logo=githubactions&amp;logoColor=white"></a>
</p>

## Product preview

[![Dashboard with eligibility results, checklist progress and document review](docs/assets/dashboard.png)](docs/assets/dashboard.png)

| Discover schemes | Review progress |
|:---:|:---:|
| [![Search and filter welfare schemes](docs/assets/schemes.png)](docs/assets/schemes.png) | [![Eligibility history and remaining tasks](docs/assets/analytics.png)](docs/assets/analytics.png) |

<sub>Local screenshots of the React app using synthetic account data and sample catalogue records. Select an image to enlarge it.</sub>

## Why AidFlow

A citizen may find a scheme on one site, read its eligibility rules on another and receive a correction request by email weeks later. A missing certificate can mean another trip to a service centre. AidFlow brings the requirements, available evidence and next action together while the citizen still has time to act.

## Features

| Citizen question | What AidFlow does |
|---|---|
| What can I apply for? | Search government schemes by keyword and category. Compare benefits and follow official links. |
| Why did I match? | Check a profile against stored eligibility rules. See missing criteria and personalized recommendations based on the results. |
| Are my documents ready? | Extract text from scans and PDFs, compare fields with the profile and flag mismatches for review. |
| What do I need to do next? | Generate a scheme checklist, track missing evidence and prepare a package with a saved profile and document snapshot. |
| Where is my application? | Link a submission receipt, review timeline events and optionally connect Gmail with read-only consent. |
| What changed? | Read notifications, compare eligibility checks and track outstanding checklist items in Analytics. |
| Can I ask for help? | Ask the assistant about schemes and next steps. Rule-based responses remain available without Groq. |
| Who can see my records? | Supabase sign-in, owner checks and role-based access separate citizen records and admin operations. |

## How it works

```mermaid
flowchart LR
    A[Register and add a profile] --> B[Find schemes and check eligibility]
    B --> C[Review evidence and prepare a package]
    C --> D[Submit on the official portal]
    D --> E[Link receipt and track updates]
```

**The citizen submits the application.** An AidFlow package code identifies a saved package. Only the issuing authority can confirm submission, eligibility or approval.

---

## Architecture

The [Railway entry point](aidflow_server.py) serves the built React app and FastAPI on one origin. The diagram describes the deployment configuration in this branch. Dashed connections are optional.

```mermaid
flowchart TB
    subgraph Rail["Railway · one container / one Uvicorn process"]
        UI[React + Vite build] -->|/api/v1| API[FastAPI]
        API --> OCR[PaddleOCR subprocess]
    end
    subgraph SB[Supabase]
        Auth[Auth]
        DB[(PostgreSQL)]
        Objects[Private Storage]
    end
    UI -->|Session refresh| Auth
    API --> Auth
    API --> DB
    API --> Objects
    API -.-> Groq[Groq]
    API -.-> Mail[Gmail API]
    Flow[n8n workflows] -.->|Webhooks| API
    subgraph Local["Optional · local scale rehearsal"]
        Cache[(Redis cache and limits)]
        Queue[(Redis job queue)] --> Worker[RQ OCR worker]
    end
    API -.-> Cache
    API -.-> Queue
    Worker -.-> Objects
    Worker -.-> DB
```

The default path runs verification in the app. Setting `OCR_QUEUE_URL` moves it to a worker. The [local operations guide](ops/README.md) covers Caddy, two API replicas, Redis and RQ. These services are independent of the single-container setup. See [runtime configuration](docs/setup.md), [Gmail architecture](docs/gmail/architecture.md) and [n8n workflows](n8n/README.md).

<details>
<summary><strong>Technology stack and project structure</strong></summary>

| Layer | Tools |
|---|---|
| Frontend | React 19, Vite, Tailwind CSS, React Router, Axios, Framer Motion, Recharts, Lucide |
| Backend | Python 3.12, FastAPI, Uvicorn, Pydantic |
| Data | Supabase Auth, PostgreSQL, PostgREST, Storage |
| AI and document processing | PaddleOCR, OpenCV, PDFium, RapidFuzz, optional Groq |
| Security | Row-level security, OAuth 2.0, Fernet, pyHanko signature checks |
| Testing | pytest, unittest, HTTPX, PGlite, GitHub Actions |
| Infrastructure | Docker, Railway, optional Redis, RQ, Caddy, OpenTelemetry and n8n |

```text
frontend/src/          React pages, shared components, auth and routing
backend/app/           FastAPI routers, schemas, services and utilities
backend/tests/         API, rule, OCR and database regression tests
supabase/migrations/   Ordered schema, policies and catalogue seed data
aidflow_server.py      Same-origin API, assets and SPA routes
Dockerfile             Railway build and startup
ops/                   Local scaling, backup and rollout rehearsals
n8n/workflows/         Optional workflow exports
docs/                  Setup, Gmail, review evidence and visual assets
```

</details>

## Engineering and performance

- **Discovery** uses debounced, cancellable search and six schemes per page. Optional Redis caches common catalogue pages for 60 seconds. Admin edits invalidate the shared cache. Application lists load related records together.
- **Delivery** uses precompressed Brotli for static JavaScript and CSS. Authenticated API data stays out of that asset cache.
- **Reliability** combines per-identity rate limits, submission IDs for idempotent retries and a Redis circuit breaker. Structured request logs, an admin latency endpoint and optional OpenTelemetry spans support diagnosis.
- **OCR** admits one document write at a time in the single-process setup. A busy request receives HTTP 429 with `Retry-After: 5`. The page retains the selected file for retry. One synthetic A4 scan peaked at **800.8 MiB** under a 1 GiB Docker limit. Larger or more complex files remain a risk.

**Local load test · 20 concurrent clients** on Apple Silicon with Caddy, two API replicas, Redis, local PostgreSQL/PostgREST and simulated Auth and Storage. The catalogue was warm. These short runs measure the local stack only.

| Workload | Requests | p95 | Requests/s | Errors |
|---|---:|---:|---:|---:|
| Catalogue | 2,000 | 45.20 ms | 460.06 | 0% |
| Mixed reads | 500 | 86.82 ms | 332.13 | 0% |

[Full test report](TEST_REPORT.md) · All 32 checks, account isolation, workload definitions, percentiles at 1–20 clients and remaining risks.

## Security and privacy

Supabase manages passwords. The browser holds a JavaScript-accessible bearer session. FastAPI validates identity and scopes privileged queries to the owner because the service role bypasses RLS. Documents use private storage and signed links.

Gmail access requires separate OAuth consent. Stored refresh credentials are encrypted. When enabled, Groq can receive OCR text with recognizable Aadhaar numbers masked to the last four digits. Other identifying text may remain. **Use synthetic data for demos.** Keep service credentials, OAuth secrets and encryption keys out of Vite, screenshots and Git. See [security guidance](SECURITY.md).

## Getting started

Use Python 3.12, Node.js 24 with npm, and an isolated Supabase project with Auth and Storage. For a fresh checkout, clone [AidFlow AI](https://github.com/Navanit48/aidflow-ai) and enter the repository root.

```bash
git clone https://github.com/Navanit48/aidflow-ai.git
cd aidflow-ai
```

1. Review and apply the [14 SQL migrations](supabase/migrations) in filename order to the empty test project. Check existing migration history before upgrading any populated database.
2. Create local configuration without overwriting existing files.

```bash
cp -n backend/.env.example backend/.env
cp -n frontend/.env.example frontend/.env
```

3. Fill in `SUPABASE_URL` and `SUPABASE_ANON_KEY` in the backend and the corresponding `VITE_` values in the frontend. Set `SUPABASE_SERVICE_ROLE_KEY` **only** in the backend. Leave Gmail polling off and optional keys blank. See [setup and Docker notes](docs/setup.md) for native OCR dependencies.

**Terminal 1 · API**

```bash
cd backend
python3.12 -m venv venv
source venv/bin/activate
python -m pip install -r requirements.txt
GMAIL_SYNC_ENABLED=false python -m uvicorn app.main:app --reload --no-access-log
```

**Terminal 2 · Web app**

```bash
curl -fsS http://127.0.0.1:8000/health
cd frontend
npm ci
npm run dev -- --host 127.0.0.1 --port 5173 --strictPort
```

Open [the local dashboard](http://127.0.0.1:5173/dashboard) and sign in or register. Use the [synthetic walkthrough](docs/review/walkthrough.md) to compare matching and mismatched documents.

## Testing

From the root, with the backend environment installed and isolated test settings in place, run the same checks as [CI](.github/workflows/ci.yml).

```bash
(cd backend && GMAIL_SYNC_ENABLED=false venv/bin/python -m pytest -q)
(cd frontend && npm ci && npm run build)
```

<details>
<summary><strong>Optional native OCR and database integration tests</strong></summary>

With the Paddle dependencies and models available, run the scanned document test. First use may download model files.

```bash
(cd backend && GMAIL_SYNC_ENABLED=false AIDFLOW_TEST_PADDLE=1 venv/bin/python -m pytest -q tests/test_scanned_ocr.py)
```

The SQL harness creates a disposable in-memory database with Auth and Storage fixtures. It checks migrations, ownership, status transactions and replay.

```bash
tools=$(mktemp -d)
npm install --prefix "$tools" --no-save @electric-sql/pglite@0.3.15
PGLITE_MODULE="$tools/node_modules/@electric-sql/pglite" node backend/tests/gmail_transactions.cjs
```

</details>

## Limitations and roadmap

- Screening and document checks are preliminary. Always confirm current requirements with the authority. Further testing should cover small print, varied scan quality and peak container memory.
- Gmail polling defaults to off. Digital India Internship offer subjects with linked IMEITY references can surface for review. Automatic decisions require independently verified sender formats. [Coverage by scheme](docs/gmail/architecture.md) explains the gaps. The [sandbox events](docs/gmail/verification.md) used synthetic communications.
- Pending status transitions can still require per-record writes. Cross-replica alerts, scheduled recovery of Auth and stored files, and production capacity validation remain open.

## Contributors

[Navanit Merla](https://github.com/Navanit48) · Pranav Singh

[Contributing](CONTRIBUTING.md) · [Project brief](docs/review/project-brief.md) · [Historical verification](docs/review/verification.md)

---

<p align="center"><strong>AidFlow AI</strong> &nbsp; · &nbsp; <a href="#top">Back to top ↑</a></p>
