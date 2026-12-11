# AidFlow AI — academic project brief

## Problem, contribution and evidence

Citizens can already visit individual government portals to check an application. Requiring the same person to transcribe each change into a second system adds work. AidFlow combines scheme discovery, preliminary document checks, application preparation and a timeline that can update from supported communications in a consenting citizen’s Gmail account. A citizen can link a reference once and close the site. The backend continues polling while it is running.

The December 10, 2026 college demonstration exercised Google OAuth and the real Gmail API with two controlled, synthetic messages. The operator saw both changes in the timeline. Independent queries the following day confirmed two matching processing receipts, two notifications and one deadline-bearing task. This demonstrates automatic acquisition and organization for a known format. Reduction in portal visits, time saved and benefit uptake have not been measured in a citizen study.

## Architecture and trust boundaries

| Component | Technology and responsibility |
|---|---|
| Citizen interface | React 19, Vite 6, React Router, Tailwind CSS, Axios, Framer Motion, Lucide and Recharts. Protected routes expose discovery, eligibility history, uploads, checklists, application review and timelines, analytics, notifications and chat. The interface obtains session state through Supabase Auth. |
| HTTP service | Python, FastAPI, Uvicorn, Pydantic and the Supabase Python client. API dependencies verify the citizen bearer token. Service-role database operations filter by owner. Privileged scheme and admin operations have additional role checks. |
| Persistence | Supabase Auth identifies citizens. PostgreSQL stores application data, relationships and timelines. Row-level security scopes citizen reads. Supabase Storage keeps uploaded originals in a private documents bucket with short-lived signed viewing URLs. |
| Document processing | Native PDF text extraction or local OCR using PDFium, OpenCV and PaddleOCR/PaddlePaddle. Structured field extraction uses optional Groq with a regex fallback. RapidFuzz and deterministic checks compare grounded fields to the profile. QR consistency and PDF signature checks use OpenCV and pyHanko. |
| Gmail service | FastAPI endpoints, HTTPX calls to Google, PKCE, encrypted server-side credentials via Fernet and a lightweight polling thread. Database leases coordinate concurrent API workers. Gmail parsing and status decisions run locally. |
| Recommendations and assistant | Rule-based eligibility explanations and dashboard insights. Saved conversations can use the deterministic assistant or an optional Groq provider. Application tracking questions use scoped local context. |
| Optional automation | Three n8n workflow templates handle scheduled deadline reminders, external status ingestion and stale-application nudges. They require separate runtime and delivery credentials to operate. Gmail tracking runs inside FastAPI. |

A package has an internal database UUID, a displayed AidFlow code and an independently supplied government reference. AidFlow saves a profile, eligibility result and document snapshots when preparing the package. The citizen submits on the relevant official portal. The application row projects the latest status, and the event history records whether each event originated in AidFlow, a user report, an authenticated webhook, Gmail or the Gmail sandbox.

## Core algorithms and workflows

1. **Eligibility.** Derive age from date of birth, evaluate nested AND/OR rule groups against saved profile fields, and retain explanations for satisfied and failed conditions. Rank active schemes by the proportion of evaluated explanations that matched. A missing rule set scores zero. A score of at least 70% is labeled eligible and 40–69.9% partially eligible. Official adjudication remains with the department.
2. **Document review.** Validate the selected category, file type, size and signature. Extract first-page text, mask Aadhaar-like numbers, ground extracted fields in that text, normalize names and dates, and compare relevant fields with the applicant. The Aadhaar check also requires card-heading or issuer evidence and an identifier pattern. Conflicting exam text or insufficient category evidence requires review. Photographs require visual review. OCR confidence and field similarity are preliminary evidence.
3. **Preparation.** Compare selected documents with the scheme’s mandatory types, expiry and age requirements. Snapshot acceptable attachments and profile values through a transactional package write. Internal stages lead from saved package to preliminary verification and readiness for official submission. Current external stages display as named events. The checklist percentage measures completed tasks.
4. **Consent and acquisition.** Start read-only Google consent after AidFlow login. Validate short-lived single-use state and browser binding, then complete the code exchange under the originating citizen’s authenticated session. Record the verified mailbox and encrypted refresh token. A leased worker captures Gmail’s history ID, searches a bounded 30-day window and pages matching IDs. Later runs intersect changes with targeted searches. An expired history ID triggers bounded reconciliation. Successful passes advance the cursor. Transient failures back off and revoked grants require reconnection.
5. **Classification.** Check exact configured sender and subject, Gmail trace and aligned mail authentication, MIME structure and size. Read supported inline text only, convert HTML to inert text and validate the configured vocabulary and reference format. Extract only stated actions, reasons and deadlines. Missing, conflicting, unsupported or hypothetical decisions go to review. The worker does not send Gmail content to an LLM.
6. **Association and transaction.** Match the connection owner, scheme and exact official reference. An authenticated acknowledgement with an unknown reference can produce a suggestion. The citizen can link it to a package or create an external-only record. The database locks the connection and application, checks the lease and chronology, records a unique receipt, calls the shared status transaction, creates the notification and attaches an explicit action to the checklist. Failures roll back together. Same-message replay and repeated equivalent status evidence have separate duplicate checks.
7. **Presentation.** The visible application detail refreshes every five seconds, dashboard every fifteen and notification panel every thirty. The worker runs independently at its configured interval (45 seconds for the demo, 300 seconds by default when enabled). Later review messages can follow a query. The interface shows historical actions with their dates so citizens can see what was requested.

## Hosted data model

The following eighteen public tables were observed in the configured Supabase project. Auth users and private Storage objects belong to Supabase-managed schemas.

| Tables | Principal data and relationships |
|---|---|
| `user_profiles` | Citizen profile and role linked to an Auth user. Demographic and household fields supply rule inputs. |
| `schemes`, `scheme_rules`, `scheme_required_documents` | Scheme slug, ministry, eligibility and benefit summaries, official URL and deadline. Child rows hold rule definitions, document types, mandatory flags, accepted formats and maximum ages. |
| `eligibility_checks`, `eligibility_results` | Dated owner/profile snapshot and match count. Per-check, per-scheme rows store scores and passed/failed explanations. |
| `documents`, `ocr_results` | Owner, selected type, file metadata, private storage path and processing state. Document-linked OCR results store text, extracted fields, confidence and authenticity signals. The adapter supports the hosted legacy verification columns. |
| `applications`, `application_documents`, `application_events` | Owner, scheme, optional eligibility check, package snapshots, reference, timestamps and latest state. Attachment rows link document snapshots. Events persist status, source, chronology, idempotency key and structured Gmail evidence when applicable. |
| `checklists`, `checklist_items` | Owner and scheme with child tasks, completion state and optional due date. Email-derived tasks reference the specific source event. |
| `notifications`, `assistant_conversations` | Owner-scoped notification title, content, metadata, time and read flag. Conversations store messages and timestamps by owner. |
| `gmail_oauth_states`, `gmail_connections`, `gmail_messages` | Short-lived OAuth exchanges, mailbox connection and encrypted refresh credential, lease/cursor/health fields, and unique connection/message receipts. Review receipts can hold minimized structured findings and an application link. Browser roles lack direct access. |

The main write functions are `save_aidflow_package`, `record_external_event`, `gmail_connect`, `gmail_claim`, `gmail_link`, `gmail_ingest`, `gmail_pending` and `gmail_forget`. The Gmail migration is stored locally as `20261210114628_gmail_tracking.sql`. The hosted deployment recorded matching SQL under version `20261210124334`. This verification required no schema migration.

## API inventory

Routes below come from the running code’s FastAPI OpenAPI definition. Paths beginning with `/api/v1` are grouped by feature. Interactive documentation is available at `/api/docs` and the machine-readable specification at `/api/openapi.json`. Webhook endpoints require the configured webhook secret. The OAuth callback validates flow state and browser binding.

| Resource | Methods and paths |
|---|---|
| gmail | `GET / DELETE /gmail`<br>`POST /gmail/authorize`<br>`GET /gmail/callback`<br>`POST /gmail/finish`<br>`POST /gmail/sync`<br>`PUT /gmail/references/{application_id}`<br>`POST / DELETE /gmail/reviews/{review_id}`<br>`DELETE /gmail/history` |
| auth | `POST /auth/register`<br>`POST /auth/login`<br>`POST /auth/logout`<br>`POST /auth/refresh`<br>`GET /auth/me`<br>`PUT /auth/profile` |
| schemes | `GET / POST /schemes`<br>`GET /schemes/search`<br>`GET / PUT / DELETE /schemes/{scheme_id}`<br>`GET /schemes/{scheme_id}/required-documents` |
| eligibility | `POST /eligibility/check`<br>`GET /eligibility/history`<br>`GET /eligibility/history/{check_id}` |
| documents | `POST /documents/upload`<br>`GET /documents`<br>`GET / DELETE /documents/{document_id}`<br>`GET /documents/{document_id}/status`<br>`POST /documents/{document_id}/verify` |
| checklists | `POST /checklists/generate`<br>`GET /checklists`<br>`GET /checklists/{checklist_id}`<br>`PATCH /checklists/{checklist_id}/items/{item_id}` |
| analytics | `GET /analytics/dashboard`<br>`GET /analytics/admin` |
| notifications | `GET /notifications`<br>`PATCH /notifications/{notification_id}/read`<br>`PATCH /notifications/read-all` |
| webhooks | `GET /webhooks/n8n/due-reminders`<br>`POST /webhooks/n8n/reminder-sent`<br>`POST /webhooks/n8n/status-update`<br>`POST /webhooks/n8n/parse-status`<br>`GET /webhooks/n8n/stuck-applications`<br>`GET /webhooks/n8n/applications/{application_id}/state`<br>`POST /webhooks/n8n/nudge-sent` |
| assistant | `GET / POST /assistant/conversations`<br>`GET / DELETE /assistant/conversations/{conversation_id}`<br>`POST /assistant/conversations/{conversation_id}/messages` |
| applications | `POST /applications/preview`<br>`GET / POST /applications`<br>`POST /applications/{application_id}/external-status`<br>`GET /applications/{application_id}` |
| health | `GET /health` |

Add `/api/v1` to the listed paths except `/health`, which is at the server root.

## Source coverage and privacy

The shipped catalog contains twelve schemes. Digital India Internship documents offers by email. With a linked IMEITY reference, AidFlow can surface a matching subject for review. The post-matric scholarship entry documents NSP portal/SMS communication. PMAY, PM-KISAN, PM-JAY, Sukanya Samriddhi, NFSA, MGNREGA, Stand-Up India, PM Fasal Bima, Ujjwala 2.0 and Atal Pension have no enabled department decision template. PM-JAY was the package used for the explicitly labeled sandbox demonstration. Extending automatic department coverage requires a verified origin, real communication samples, reference rules and reviewed status meanings. [Per-scheme evidence](GMAIL_TRACKING_ARCHITECTURE.md#communication-sources-in-this-checkout)

Google’s read-only permission technically covers the mailbox. AidFlow limits its queries by sender/subject or linked internship references and time. It skips attachment downloads and stores structured event evidence instead of retaining email bodies. Email-derived actions may themselves contain sensitive details. Receipts age out after 35 days on successful sync. Disconnect removes the credential and attempts Google revocation. A separate confirmed operation can erase saved Gmail tracking history. OCR text from a separately uploaded document may go to Groq when configured. This is a different data path from Gmail.

## Evaluation and limitations

| Evidence | Result |
|---|---|
| Live Mac demonstration | Operator observed successful Google OAuth and two automatic sandbox updates on ports 5174/8012. The real Gmail API carried synthetic communications. |
| Hosted records | Query Raised at 18:24:09 IST on December 10 requested an income certificate by January 15, 2027. Under Government Review followed at 18:32:11 IST. Two matched receipts, two owner notifications, one event-linked task and the latest status persisted into December 11. |
| Hosted isolation | Authenticated-role reads using the owner subject saw 1 application, 2 events, 2 notifications and 1 task. A different subject saw zero rows for each same target. |
| Repeatability | 154 backend tests passed. The 36-test unittest subset and disposable PostgreSQL migration/transaction harness passed. Production frontend build passed. All 12 catalog rows had source text in rendered React markup. |
| Outstanding verification | The hosted ingestion function returned duplicate for both original message IDs in a rollback-only replay. The worker’s controlled same-message rescan was queued. A newer successful host sync had not been observed at the last check. Chrome clipboard copying and an independent browser reload were unavailable in the managed session. |

Benefits depend on citizens having email access, giving consent and actually receiving a supported communication. Portal-only updates, changes older than the reconciliation window and undocumented templates can leave a stale or unknown status. AidFlow cannot measure government processing percentages, determine official eligibility, authenticate an identity with UIDAI, guarantee delivery, or submit an application to a department. Only the first document page is processed in the current verification pipeline. Google testing-mode authorization can expire and public deployment requires appropriate Google review. Production-scale latency, comprehensive language coverage and accessibility outcomes have not been established.

The project can be demonstrated on the existing Mac with FastAPI, React and the configured Supabase project. No local Docker, n8n or separate message queue is needed for automatic Gmail acquisition. [Setup and startup commands](GMAIL_SETUP.md) · [Faculty walkthrough](FINAL_REVIEW_DEMO.md#gmail-faculty-demonstration) · [Verification details](GMAIL_TRACKING_TEST_REPORT.md)
