# Gmail tracking verification · 10 December 2026

**Overall — PARTIALLY VERIFIED.** AidFlow implements the real Google OAuth and Gmail REST protocols. Offline transport, worker and PostgreSQL tests passed. The hosted schema was subsequently deployed and inspected through the remote connector. Live Google consent and mailbox delivery still await a citizen’s browser session.

## Results

| Check | Classification | Observation |
|---|---|---|
| Backend | VERIFIED | 150 pytest cases passed in the final run, including 38 Gmail-specific cases. Original suite passed all 112 before the new cases were added. The unittest-compatible subset passed 36. The existing venv passed pip check. |
| OAuth HTTP flow | VERIFIED with mocked Google | FastAPI ASGI requests exercise initiation, read-only scope, PKCE challenge/verifier, cookie binding, invalid/expired/replayed state and cross-account finish. Code exchange, encrypted storage, profile address, public response redaction and revocation run against an HTTP transport fixture. |
| Scheduled worker | VERIFIED with mocked Google and persistence adapter | The actual worker thread started, claimed an account, obtained an access token, queried the mailbox, classified a message, recorded its reference and committed its checkpoint without an open page or a manual sync call. The stop signal joined the thread. |
| Retrieval, parsing and failure recovery | VERIFIED with mocked Google | Tests exercised pagination, incremental history, expired history, daily reconciliation, missing/ambiguous references, HTML and conflicting MIME alternatives, malformed encoding, sender/relay authentication, quoted/hypothetical decisions, skip-attachment behavior, metadata-only internship discovery, token rotation, revoked grants, rate limits, network errors, retry delay and preservation of the successful cursor. |
| PostgreSQL and migration | VERIFIED on disposable PostgreSQL | PGlite 0.3.15 executed all repository migrations in order. The harness supplies Supabase Auth/Storage namespace and role fixtures and loads uuid-ossp. The Gmail transaction calls the project's actual record_external_event function. Service-role tests covered owner isolation, one-time state, conflicting worker claims, stale lease rejection, duplicate message and repeated-status prevention, timestamps, notifications, explicit checklist tasks, ambiguous matches, later reference linking, external-only creation, rollback on a forced notification failure, disconnect and history deletion. Credential tables and worker RPCs denied browser-role grants. |
| Multi-process production behavior | PARTIALLY VERIFIED | A second database claim could not acquire the active lease, and a stale lease could not ingest. The disposable runtime does not establish production load characteristics or simultaneous multi-host throughput. |
| Local assistant | VERIFIED offline | A local status question used only the owner's event, displayed source and explicit deadline, and kept private request text out of the reply. The deterministic path flags the reply for exclusion from subsequent Groq history. |
| React production build | VERIFIED | npm run build exited zero. Vite 6.4.3 transformed 2,740 modules. |
| Browser integration | BLOCKED | Uvicorn completed application startup but binding loopback 8012 failed with operation not permitted. Vite received EPERM binding loopback 5174. The installed Chrome process launched through cached Playwright and exited with SIGABRT before opening a page. No visual, redirect-cookie, refresh or live notification result in Chrome was observed. |
| Hosted Supabase migration | VERIFIED | On retry the connector authenticated. The eight previous migration entries were preserved. Supabase added 20261210124334_gmail_tracking. The stored SQL SHA-256 matched the local 20261210114628 file. All three RLS tables, six backend-only invoker RPCs, four new application/checklist columns, four named indexes, source constraint, message uniqueness and foreign keys were present. Application, event, checklist, task and notification counts matched before and after deployment. |
| Effective demo configuration | VERIFIED locally | Backend settings loaded, the Fernet key passed a round trip, the Google request selected read-only scope, offline access and S256 PKCE, and the redirect/origin/CORS matched ports 8012/5174. The worker was enabled at 45 seconds, the sandbox sender validated, and the demo scheme existed remotely. In-process health returned 200, anonymous authorization returned 401 and the credentialed CORS preflight passed. |
| Real Google consent and token exchange | BLOCKED | Requires the dedicated user's consent with FastAPI and Vite running in a host that permits local listeners. No connected mailbox was present when the hosted schema was verified. Google acceptance of the client secret and production verification are unverified. |
| Real Gmail automatic sync and faculty demonstration | BLOCKED | Both managed listener attempts returned EPERM. No successful sync was recorded during the deployment check. [Host startup](GMAIL_SETUP.md#4-start-and-authorize) · [Faculty sequence and replay checks](FINAL_REVIEW_DEMO.md#gmail-faculty-demonstration) |
| Real department email decisions | BLOCKED for automatic promotion | MeitY documents offer delivery by email. A matching internship subject is review-only. No actual department sender/template pair was verified. The controlled sender is explicitly synthetic. [Per-scheme evidence](GMAIL_TRACKING_ARCHITECTURE.md#communication-sources-in-this-checkout) |

## Reproduction

Use the existing Intel macOS 12.7.6 checkout. Python 3.12.7, Node 24.8.0, Chrome and the backend venv were present. The managed environment denied the RAM query. The production implementation adds no service process beyond the existing API and its polling thread.

From the repository root, run in separate shells:

```bash
cd backend
venv/bin/python -m pytest -p no:capture -q
venv/bin/python -m unittest discover -s tests -v
venv/bin/python -m pip check
```

```bash
cd frontend
npm run build
```

For the SQL regression test, supply an installed PGlite package to the standalone harness. It creates a fresh, in-memory PostgreSQL instance, independent of the hosted project. On this review Mac:

```bash
PGLITE_MODULE="$HOME/.cache/firebase/tools/lib/node_modules/@electric-sql/pglite" node backend/tests/gmail_transactions.cjs
```

The SQL fixture and HTTP fixture exercise separate boundaries. Testing same-message replay against a real Gmail history ID, mailbox delivery delays, mobile layouts and Google testing-mode expiry requires the live rehearsal. Use the 45-second interval for that rehearsal and record the observed timestamps and counts without sharing tokens or citizen mail.

## Change inventory

| Area | Created | Modified |
|---|---|---|
| Backend OAuth and worker | `backend/app/routers/gmail.py`, `backend/app/services/gmail_client.py`, `gmail_sources.py`, `gmail_parser.py`, `gmail_worker.py` in that services directory | `backend/app/config.py`, `backend/app/main.py`, `backend/requirements.txt`, `backend/.env.example` |
| Application, assistant and notifications | — | `backend/app/routers/analytics.py`, `backend/app/routers/notifications.py`, `backend/app/schemas/application.py`, `backend/app/services/application_service.py`, `checklist_service.py`, `status_tracking_service.py`, `ai/assistant_service.py` and `ai/groq_provider.py` in the services directory |
| PostgreSQL | `supabase/migrations/20261210114628_gmail_tracking.sql` | — |
| Frontend | `frontend/src/components/applications/GmailTrackingPanel.jsx` | `ApplicationCard.jsx`, `ApplicationTimeline.jsx`, `ExternalStatusPanel.jsx` in the same directory; `frontend/src/components/layout/Topbar.jsx`, `frontend/src/pages/ApplicationsPage.jsx`, `frontend/src/pages/DashboardPage.jsx`, `frontend/.env.example` |
| Tests | `backend/tests/test_gmail.py`, `backend/tests/gmail_transactions.cjs` | — |
| Documentation | `GMAIL_SETUP.md`, `GMAIL_TRACKING_ARCHITECTURE.md`, `GMAIL_TRACKING_TEST_REPORT.md` | `README.md`, `AUDIT_REPORT.md`, `FINAL_REVIEW_DEMO.md`, `n8n/README.md` |

Initial HEAD was `8bb49ac` on master. The existing edits in FINAL_REVIEW_DEMO.md, ExternalStatusPanel.jsx and ApplicationsPage.jsx were extended in place. The pre-existing AnalyticsPage.jsx changes and the untracked December 3 PM-JAY portal migration were preserved. No live credentials were added to the checkout, and no commit or push was made.

Suggested commit subject after approval: `feat: track application updates through consent-based Gmail sync`.

