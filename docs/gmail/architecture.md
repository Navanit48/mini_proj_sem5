# Gmail tracking architecture

AidFlow can reduce repeated portal visits when an authorized mailbox receives supported application communications. Official submission still occurs on the department portal. A missing email, an undocumented sender or an unsupported format can leave the externally reported status unknown.

## Request and data flow

1. The existing Supabase bearer token identifies the AidFlow citizen. An explicit **Connect Gmail** request generates independent random state, a browser binding and an S256 PKCE challenge. PostgreSQL holds hashes and an encrypted verifier for up to ten minutes of validity. The browser binding uses an HttpOnly, SameSite=Lax, path-scoped cookie with Secure over HTTPS.
2. Google returns the authorization code to FastAPI. A conditional update accepts it once for the correct state, browser and expiry. The server redirects to a fixed frontend origin without the code. An authenticated finish request checks the same AidFlow user before the server exchanges the code, checks the granted scope and reads Gmail's own profile. Only then can the database atomically consume the pending state and attach the encrypted refresh token. Each mailbox and each citizen can have one connection. Changing mailboxes requires disconnecting.
3. A single lightweight thread per enabled FastAPI process claims due accounts with a PostgreSQL row lock and SKIP LOCKED. A two-minute renewable lease and per-claim UUID fence writes made after reassignment, reconnection or disconnect. Worker network I/O runs outside the API event loop and OCR worker. Stop signals, bounded HTTP timeouts and lease expiry support shutdown and process failure. Browser visibility only controls UI refreshes.
4. The first scan covers 30 days and paginates narrowly targeted message IDs. The worker captures the mailbox history ID **before** searching. Subsequent scans compare history IDs and request only added message IDs, then intersect them with filtered Gmail search results. It never fetches metadata or bodies for unrelated history IDs. A 404 for expired history or more than 5,000 added IDs falls back to the bounded search. A daily bounded reconciliation catches delayed search indexing. A source configuration or linked internship reference change also triggers that search. A long outage can miss mail older than the window. [Gmail synchronization](https://developers.google.com/workspace/gmail/api/guides/sync)
5. For an enabled sender and exact subject, the worker inspects From, receiver trace, authentication results, labels and message size. It checks MIME structure without body data before fetching a small authenticated inline text message. It ignores sent mail, drafts, spam and trash. Attachments, oversized mail, ambiguous parts and unsupported content stay in review. The worker never calls the attachment endpoint. A separate internship rule checks only matching subject metadata for an already linked reference.
6. The deterministic extractor accepts an exact reviewed format and status vocabulary, one reference and a known scheme. It can retain an explicit document/correction request, rejection reason, deadline and timezone-aware event time. With no reported timestamp, the event uses Gmail's internal receipt time. HTML is converted to inert text. Differing multipart alternatives, unknown statuses and hypothetical wording fail closed. Embedded instructions have no execution path.
7. The Gmail transaction holds the connection and application locks, validates ownership, exact reference and scheme, and calls the existing **record_external_event** transaction. It stores minimized evidence, event and receipt timestamps, source, message ID and reference. Repeated status wording produces no duplicate notification. New explicit evidence about the same status can produce another event. The chronological watermark also advances on a later corroborating report. A delayed or contradictory decision goes to review. Query-related tasks share the transaction with the notification. An OCR profile match cannot mark an email correction as completed.
8. Application details poll every five seconds while visible. The dashboard refreshes its recently updated applications and checklist metrics every 15 seconds; recent notifications refresh every 30 seconds. The assistant's owned application-status route responds locally with the AidFlow ID and normalized status. It labels demo references and excludes these local assistant replies from subsequent Groq history. Mail bodies, identifiers, email action descriptions and attachments are outside the extraction provider path.
9. The worker advances its checkpoint only after all candidate pages and writes succeed. Processing receipts make retries safe. Google errors persist a bounded exponential delay with jitter; numeric Retry-After is honored. Revoked or expired grants require reconnection. Sync Now uses the same lease and respects backoff. In normal operation the citizen can close the site.

## Storage and ownership

| Entity | Stored data and lifecycle |
|---|---|
| gmail_oauth_states | One pending flow per AidFlow user. Browser/state hashes, encrypted PKCE verifier and encrypted callback code. Consumed on successful exchange. Expired rows are ineligible immediately and cleaned on subsequent authorization or successful sync. |
| gmail_connections | Owner, Gmail profile address, Fernet-encrypted refresh token, cursor, lease, retry state and successful sync time. Access tokens are short-lived in process memory. Local disconnection deletes this row and attempts remote revocation. |
| gmail_messages | Unique connection/message ID, disposition, bounded structured finding for reviews and optional application link. Successful events clear the duplicate evidence from this table. Dismiss clears review details. Successful sync cleans records older than 35 days. Disconnect cascades to all these rows. |
| applications | Existing acknowledgement_number is the citizen-confirmed external reference. application_code and UUID remain internal. tracking_only identifies an explicitly created external record with no saved document package. The existing status projection and timeline remain compatible with the webhook. |
| application_events / notifications / checklist_items | Gmail and Gmail sandbox sources are distinct. The event holds structured evidence. Notification text and checklist descriptions carry only the reported decision or action. A checklist item links to its source event. |
| Deletion | Disconnect stops polling, deletes credentials and pending reviews, and preserves application history. **Delete saved Gmail tracking history** after disconnect removes email events, dependent tasks and Gmail notifications, and rebuilds status from surviving events. A Gmail-only external record with no surviving events is removed. Citizen-linked references on existing packages remain. Account deletion cascades through owned records. |

The three Gmail tables have RLS enabled, revoked browser privileges and no client-readable policies. The service-role backend validates bearer identity on every citizen operation. New RPCs run with invoker rights and explicit service-role execution grants. The key belongs in a separate secret store with restricted access, and backups containing structured application evidence require the same protection. No Gmail credential belongs in frontend configuration, n8n or browser storage.

Unknown verified acknowledgements become suggestions. The citizen can choose an existing owned package for the same scheme or create an external record. Ambiguous matches require a choice. Other verified updates with unknown references wait for a matching link and are reconsidered by the worker. Unauthenticated messages cannot be promoted to official status by confirming a suggestion.

## Communication sources in this checkout

The registry is in `backend/app/services/gmail_sources.py`. No department sender and decision template pair has been verified for automatic promotion in the shipped registry. A support address, OTP, passbook, registration email or portal status page is insufficient evidence for that promotion.

| Seeded scheme | Available evidence and shipped behavior |
|---|---|
| Digital India Internship | The student manual confirms offer letters by registered email. The tracker uses an application reference and registered email. A published result shows a historical IMEITY-year-number family. AidFlow searches only subjects containing “internship” and an already linked reference in that family. Such a match produces a review item. The exact outbound address, subject convention, offer text and attachment handling remain unverified. [Student manual](https://intern.meity.gov.in/public/assets/Files/Digital_India_Internship_Scheme_for_Students_manual.pdf) · [Official tracker](https://intern.meity.gov.in/track-application) · [Historical reference examples](https://intern.meity.gov.in/uploads/results/1746439786_Result%20of%20selected%20Candidate%20%283%29.pdf) |
| Post-Matric Scholarship for SC Students | NSP describes SMS and portal status notifications. Email decisions unverified. [Institute FAQ](https://scholarships.gov.in/public/FAQ/NSPInstituteFAQV1.7.pdf) |
| PM Awas Yojana | Urban assessment tracker accepts an assessment ID. Email source unverified. [Official tracker](https://pmaymis.gov.in/Track_Application_Status.aspx) |
| PM Kisan | Registration and payment status are available through Know Your Status. Email source unverified. [PM Kisan](https://pmkisan.gov.in/) |
| PM Fasal Bima Yojana | Farmer application tracking is available on the portal. The portal registration FAQ describes email/SMS for registration approval by a hierarchy. That registration flow does not establish a farmer claim decision format. [Portal](https://pmfby.gov.in/) · [Registration FAQ](https://pmfby.gov.in/pdf/FAQ%E2%80%93For%20Portal.pdf) |
| Ayushman Bharat PM-JAY | Beneficiary portal available. No confirmed application-status sender or format. The default **controlled sandbox** demonstration uses this scheme's package and an explicit DEMO reference. [Beneficiary portal](https://beneficiary.nha.gov.in/) |
| Sukanya Samriddhi Yojana | India Post documents account access and ePassbook services. Application decision email unverified. [India Post savings services](https://www.indiapost.gov.in/banking-services/savings) |
| National Food Security Act | National portal provides CRF status and state-specific services. Application decision email unverified. [CRF lookup](https://nfsa.gov.in/Default.aspx) · [State portals](https://nfsa.gov.in/portal/State_Portals) |
| MGNREGA | No verified job-card application status email format identified. The seeded portal is available for direct lookup. [Scheme portal](https://nrega.nic.in/) |
| Stand-Up India | Department of Financial Services describes the lending channels and program period. No uniform bank decision sender or template verified. [Department scheme page](https://www.financialservices.gov.in/node/3468) |
| Ujjwala Yojana 2.0 | Official FAQ directs applicants awaiting status to the distributor or helpline. Email decision format unverified. [PMUY FAQ, Q33](https://www.pmuy.gov.in/faq.html) |
| Atal Pension Yojana | PFRDA describes subscriber SMS/app updates. No application decision email template verified. [PFRDA FAQ](https://www.pfrda.org.in/hi/w/faqs/atal-pension-yojana) |

For an additional production source, first verify the issuing organization, outbound address, authenticated original, actual subject and complete redacted format. Confirm the documented meaning of every allowed status and test contradictory texts. An operator can point `GMAIL_SOURCE_REGISTRY` to a backend-only JSON array. Each entry requires a seeded `scheme`, exact lowercase `sender`, exact `subject`, `reference_pattern`, an exact terminology-to-existing-status `terms` object and `evidence_url`. A `body_template` can match native literal wording with one `{reference}` and `{status}`, optionally `{document}`, `{correction}`, `{reason}`, `{deadline}` and `{event_time}`. Without a template, the parser expects the labeled fields in the demonstration guide. The verified sender/subject/template combination must identify exactly one scheme. Adding a new sender or changing a template is a reviewed operator change. A new status such as “disbursed” requires its own validated status semantics before promotion.

The sandbox entry exists only when `GMAIL_SANDBOX_SENDER` is explicitly set. Its exact subject, synthetic DEMO reference, matching scheme, aligned DKIM and DMARC, and controlled vocabulary are mandatory. Receiver authentication is evidence about message origin. It does not independently establish a department's decision or authorize submission.

## API

Paths are relative to `/api/v1`. All except the Google callback require an AidFlow bearer token. The cookie-bearing operations use credentialed requests from the configured origin.

| Method and route | Purpose |
|---|---|
| GET /gmail | Confirmed connection, address, last success, worker settings, scheme catalog and up to 50 pending review items. |
| POST /gmail/authorize | Start consent and set browser binding. Returns only the Google authorization URL. |
| GET /gmail/callback | Validate single-use state and browser cookie, record encrypted code, redirect to fixed Applications page. |
| POST /gmail/finish | Complete code exchange under the original authenticated owner. |
| POST /gmail/sync | Queue a recovery poll. HTTP 202 acknowledges the request; completion is visible in connection state. |
| DELETE /gmail | Delete the connection and return whether Google revocation was confirmed. |
| DELETE /gmail/history | Explicitly remove saved email history after disconnecting. |
| PUT /gmail/references/{application_id} | Bind a reference using JSON `{"reference":"DEMO-1234"}`. This does not record a government status. |
| POST /gmail/reviews/{id} | Confirm an authenticated suggestion using `{"application_id":"<uuid>"}` or `{"create":true}`. |
| DELETE /gmail/reviews/{id} | Dismiss and clear structured review details. |

The existing application detail, dashboard, checklist, notification and authenticated n8n endpoints remain the readers and fallback ingestion channels. The three n8n workflows are optional. No n8n installation, Pub/Sub topic, SMTP credential, Redis instance or extra database is required for Gmail polling.

