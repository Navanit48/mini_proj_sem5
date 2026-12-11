# AidFlow AI

AidFlow AI helps people discover Indian government welfare schemes, check their eligibility, and organize application tasks. The MVP combines a React frontend, FastAPI backend, and Supabase for authentication, PostgreSQL data, and document storage.

For the tested college review workflow, startup commands, and synthetic fixtures, see [FINAL_REVIEW_DEMO.md](FINAL_REVIEW_DEMO.md). The [audit report](AUDIT_REPORT.md) records live results and remaining limitations.

## Automatic Gmail tracking

Citizens can link an official reference once and authorize read-only Gmail access after signing in. While FastAPI runs, a background worker retrieves supported application communications and updates the existing timeline, dashboard, notifications and explicit follow-up tasks. Supported communications can reduce repeated portal visits. Official submission remains the citizen’s responsibility.

On December 10, 2026, a dedicated account authorized Gmail and received two synthetic updates automatically through the real Gmail API. Supabase retained both events, two processing receipts, two owner notifications and one income-certificate request due January 15, 2027. The timeline labels these events **Sandbox demonstration via Gmail**. The demo polls every 45 seconds. The default configuration disables polling and specifies a five-minute interval when enabled. Of the twelve seeded schemes, Digital India Internship has documented offer email and supports subject-only discovery for review. No production department decision template ships enabled.

- [Google Cloud setup, environment and startup](GMAIL_SETUP.md)
- [Architecture, coverage of all twelve schemes, privacy and API routes](GMAIL_TRACKING_ARCHITECTURE.md)
- [Academic project brief](FINAL_PROJECT_BRIEF.md)
- [Actual verification results](GMAIL_TRACKING_TEST_REPORT.md)
- [Faculty Gmail demonstration](FINAL_REVIEW_DEMO.md#gmail-faculty-demonstration)

## Features

- Supabase registration, login, session persistence, logout, and protected routes.
- User dashboard with profile completion, latest eligibility results, uploaded document count, checklist progress, and deterministic insights.
- Scheme discovery with search, category filters, eligibility and benefit summaries, deadlines, and official links.
- Rule-based eligibility checks with saved history and deterministic recommendations.
- Scheme checklists with saved progress.
- PDF/JPEG/PNG upload, document listing, and deletion through Supabase Storage.
- Local OCR and AI Preliminary Verification with extracted fields, profile comparisons, confidence, warnings, and mismatch review.
- Pre-filled AidFlow application packages with IDs, saved snapshots, and an in-app preparation timeline.
- Per-scheme required documents with a gap analysis (missing, processing, needs review, expired, ready).
- Authenticity signals: a QR code on a document is compared with its printed name and date of birth, and signed PDFs are checked for tampering. These are preliminary signals, not government verification.
- Status tracking after submission: submitted (with acknowledgement number), under review, query raised, approved, rejected. The Gmail worker acquires supported email updates. Manual entry and configured n8n status forwarding remain available. The IMAP trigger ships disabled.
- Eligibility rules for all 12 seeded schemes, each criterion shown with a pass or fail reason.
- Personal analytics based on saved eligibility, document, and checklist data.
- Deterministic assistant with scheme explanations, saved conversation history, and profile-aware answers.

## Architecture and folder structure

```text
backend/
  app/
    routers/       FastAPI endpoints
    schemas/       Request and response models
    services/      Eligibility, checklist, document verification, applications, and assistant logic
    utils/         Supabase, storage, and provider clients
    dependencies.py Authentication and shared dependencies
  tests/           pytest suite (in-memory fake Supabase for service tests)
n8n/
  workflows/       Importable n8n workflows (reminders, status ingestion, nudges)
docs/
  screenshots/     Review screenshots
frontend/
  src/
    components/    Shared UI and feature components
    context/       Authentication context
    lib/           API and Supabase clients
    pages/         Application screens
    router/        Public and protected routes
  public/          Static files
supabase/
  migrations/      SQL schema, policies, seed data, and feature changes
```

The frontend calls FastAPI under `/api/v1`. The backend verifies Supabase Auth tokens, then uses the Supabase service client for database and Storage operations. Keep ownership filters in backend queries because that client has elevated access.

## Tech stack

- React 19, Vite, Tailwind CSS, React Router, Axios, Framer Motion, Recharts, and Lucide.
- Python, FastAPI, Pydantic, and the Supabase Python client.
- Supabase Auth, PostgreSQL, Row Level Security, and Storage.
- PaddleOCR runs locally for document text extraction. Profile comparisons and every eligibility or verification decision are deterministic rules.
- Groq is optional. When `GROQ_API_KEY` is set, the OCR text of an uploaded document (Aadhaar numbers already masked to the last 4 digits) is sent to Groq to pull out structured fields, and Groq also drafts checklists and assistant answers. Without the key, a local regex extractor is used and nothing leaves the backend.
- n8n (in `docker-compose.yml`) runs the reminder, status-ingestion and nudge workflows in `n8n/workflows/`. See `n8n/README.md`.

## Local setup

Requirements: Node.js/npm, Python 3.10+, and a Supabase project.

Apply the SQL files in `supabase/migrations/` in order for a fresh database. For an existing database, apply only migrations not yet run. The December review migrations restore notifications, restrict direct client writes and add transactional package and event writes.

Create `frontend/.env`:

```env
VITE_API_BASE_URL=http://127.0.0.1:8000/api/v1
VITE_SUPABASE_URL=https://<project-ref>.supabase.co
VITE_SUPABASE_ANON_KEY=<publishable-or-anon-key>
```

Create `backend/.env`:

```env
SUPABASE_URL=https://<project-ref>.supabase.co
SUPABASE_ANON_KEY=<publishable-or-anon-key>
SUPABASE_SERVICE_ROLE_KEY=<service-role-key>
CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173
GROQ_API_KEY=<optional>
GROQ_MODEL=llama-3.3-70b-versatile
PADDLE_USE_GPU=false
PADDLE_LANG=en
MAX_UPLOAD_SIZE_MB=5
ALLOWED_FILE_TYPES=image/jpeg,image/png,application/pdf
N8N_WEBHOOK_SECRET=<optional-webhook-secret>
```

Groq and webhook values are optional. PaddleOCR is used for preliminary document checks and may require its system/runtime dependencies. Never expose the service-role key in frontend configuration or commit local environment files.

Run the API:

```bash
cd backend
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```

In another terminal, run the frontend:

```bash
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. API documentation is at `http://127.0.0.1:8000/api/docs`. Run frontend build with `cd frontend && npm run build`; run backend tests with `cd backend && python -m pytest`. CI runs both on every push (`.github/workflows/ci.yml`).

## Screenshots

Add review screenshots under `docs/screenshots/`:

- Dashboard: `docs/screenshots/dashboard.png`
- Schemes: `docs/screenshots/schemes.png`
- Eligibility: `docs/screenshots/eligibility.png`
- Assistant: `docs/screenshots/assistant.png`
- Documents and preliminary verification: `docs/screenshots/documents-verification.png`
- Application review: `docs/screenshots/application-review.png`
- Application tracker: `docs/screenshots/applications.png`

## Known limitations and future work

- Rules cover all 12 seeded schemes, but only on fields the profile holds. Conditions such as CGPA, citizenship or land-record details are not checked; read each scheme's eligibility summary.
- Assistant responses are deterministic and limited to information stored in AidFlow. They are guidance, not official decisions.
- OCR and field comparisons are preliminary checks. OCR can misread low-quality or unsupported-language documents; users must review extracted values.
- AidFlow has no government API and never submits anything. “Ready for Government Submission” means the package is prepared for the user to submit through the official channel. Later statuses (submitted, under review, query, approved, rejected) come from supported Gmail communications, a configured webhook or a citizen’s manual report.
- The required-document lists in `scheme_required_documents` are illustrative defaults for the five document types AidFlow can read. Confirm them against each scheme's official guidelines.
- QR checks use OpenCV, which may miss a QR code in a blurry photo. A Secure QR's UIDAI signature is not verified (needs UIDAI's certificate), and DigiLocker / API Setu source-of-truth checks are not implemented.
- Automated API coverage is limited, and no frontend end-to-end suite is configured.
- Older bootstrap migrations contain overlapping idempotent table definitions. Preserve applied migration history and use the ordered SQL files for new installations.
- Future work: expand validated scheme rules and supported document parsers, add browser-level tests, and integrate official government submission/status APIs when available.
