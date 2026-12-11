# AidFlow final review walkthrough

Allow about ten minutes. Use the two synthetic PDFs in `docs/review/`. Both have a visible sample label, a fictitious identity, and an already masked sample number. Use the clean second account for a first-time walkthrough. The first account contains the rehearsal records. The private, mode-0600 file `/tmp/aidflow-review-demo-local/credentials.json` on the review Mac contains the two login pairs in that order. Open it locally before screen sharing. For a different machine, register a dedicated account in the app.

## Start on the review Mac

The audit frontend is at `http://127.0.0.1:5174`, with its backend at `http://127.0.0.1:8012/health`. Use these together. The services found on 5173 and 8000 predated the audit. If the review instances have stopped, start the following from the repository root in separate terminals.

```bash
cd backend
CORS_ORIGINS=http://127.0.0.1:5174,http://localhost:5174 venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8012 --no-access-log
```

```bash
cd frontend
VITE_API_BASE_URL=http://127.0.0.1:8012/api/v1 npm run dev -- --host 127.0.0.1 --port 5174 --strictPort
```

The installed Python 3.12 venv, Node 20 dependencies, ignored backend and frontend environment files and cached English Paddle models are sufficient on this machine. Internet access is required for Supabase Auth, Storage and PostgreSQL. Groq extraction falls back to local rules when the provider is unavailable. The two December 1 migrations have already been applied to the configured project. For a fresh Supabase project use the ordered migration files and a private documents bucket.

## Demonstration

| Step | Action | What to show |
|---|---|---|
| 1 | Sign in with the dedicated account. Reload the page. | The protected dashboard loads with the same user. |
| 2 | Open Eligibility. Set name **Mira Demo**, DOB **1995-05-01**, gender **Female**, state **Bihar**, district **Patna**, occupation **Farmer**, category **General**, annual income **120000**, land holding **1**, and BPL **Yes**. Submit the check. | Saved fields and a dated eligibility check. Reload and inspect history. |
| 3 | Open Schemes and search for **Ayushman**. | The Ayushman Bharat PM-JAY record, summary and official link. |
| 4 | Inspect its result in Eligibility and expand the explanations. | AidFlow evaluates stored conditions. A percentage is a screening score. The portal is the authority on current requirements. |
| 5 | Create the scheme checklist before verification. Open Documents, select Aadhaar Card, upload `docs/review/matching.pdf`. | One new upload moves into processing. |
| 6 | Wait for **Profile match** and expand the evidence if needed. | Mira Demo, the matching DOB and a masked number. This PDF has selectable text. For real image OCR use the synthetic income-certificate image in the fixtures folder with **Income certificate** selected. |
| 7 | Upload `docs/review/mismatch.pdf` as Aadhaar. | The file names **Lalit Sample**. Expect a name discrepancy and either **Mismatch** or **Needs review** on the legacy database. The mismatch must not become a profile match. |
| 8 | Return to Ayushman and select **Apply with AidFlow**. | Preview shows the scheme, saved profile and document requirements. |
| 9 | Attach the matching Aadhaar only. | For this scheme the seeded mandatory item is Aadhaar. Income proof is optional. Deselect the Aadhaar and try submitting to see the server reject the missing requirement. |
| 10 | Select the matching document and submit the package to AidFlow. | A saved package opens with a unique AF code. |
| 11 | Reload the detail page and inspect the saved profile, document snapshot, timeline and official portal link. | The package reaches **Ready for Government Submission**. The official handoff is performed by the applicant. |
| 12 | For this synthetic package only, open **Department updates → Link your submission receipt**. Enter **DEMO-** followed by the entire AF code as the acknowledgement number, and enter **Sandbox demonstration** as the note. Click **Save submission receipt**. Leave this page open in a visible tab. Run the command below. | The package is explicitly marked as a sandbox demonstration. The supplied reference is a test identifier. |
| 13 | Watch the timeline without refreshing. | Within a polling cycle plus request time, the external under-review event appears with a sandbox note. Repeating the command does not add another event or notification. |
| 14 | Open Assistant and ask **What is my application status?** Then ask **Which schemes match my profile?** | The first reply uses the owned package code and recorded status. The second uses available scheme/profile context. Conversation history survives a reload. |
| 15 | Return to Dashboard and Checklists. | Recent applications, document counts and checklist progress come from saved rows. A verified Aadhaar completes a matching open task if the checklist contains one. Generic tasks can be toggled manually. |

In a terminal, replace the example code with the AF code shown on screen.

```bash
cd backend
venv/bin/python review_status_event.py --api-port 8012 AF2026ABC123
```

The helper sends a labeled incoming event to the same authenticated FastAPI endpoint that n8n calls. It never writes the database directly. Inspect the response for `applied: true` and `changed: true` on first delivery. A replay returns `changed: false`. A reference mismatch gives a reason. The screenshot in `docs/review/sandbox-timeline.png` records a real browser rehearsal.

## Demonstrating n8n itself

The tested local path above works independently of n8n. For an n8n demonstration on a Docker-equipped machine, configure the root Compose environment with the backend's Supabase values and matching webhook secret, and configure frontend/.env with the public browser values. From the repository root run:

```bash
docker compose up -d --build
docker compose exec n8n n8n import:workflow --separate --input=/workflows
```

Open the local n8n editor on port 5678. In workflow 02 attach a Header Auth credential named for this integration, using header name `x-aidflow-inbound` and a separate secret of your choice. Activate workflow 02 with its IMAP node disabled. Run `venv/bin/python review_status_event.py --n8n AF2026ABC123` from backend and enter that inbound secret at its hidden prompt. Inspect the n8n execution and the AidFlow timeline. The HTTP trigger acknowledges receipt, while the parser node output identifies application or rejection. Workflows 01 and 03 send mail to addresses returned by the backend. Leave both inactive during a shared-project demonstration. Use an isolated database and a controlled mail sink for SMTP testing.

## Interpreting the evidence

- Native PDF reading and PaddleOCR produce text. Only image recognition yields a measured OCR confidence. The verification path reads the first PDF page.
- A profile match compares document fields with saved citizen data. Unsigned files can match. QR comparisons add a consistency signal. Photos require visual review.
- PDF signature validation checks cryptographic integrity and certificate trust. To use a vetted signer trust bundle set `PDF_TRUST_ROOTS_FILE` on the backend. The demo does not configure an official government certificate authority.
- AidFlow prepares a package. An official portal issues a real government acknowledgement. The sandbox demonstrates automatic **ingestion and display** after an event arrives. Live acquisition from a department requires an authorized source.
- A network failure can require another verification attempt. Use **Re-verify**. A processing job interrupted by server shutdown becomes retryable on status polling after 15 minutes.

## Gmail faculty demonstration

**December 10 live demonstration — VERIFIED for acquisition and persistence.** The operator authorized the dedicated Gmail account and saw **Sandbox demonstration via Gmail** twice. The query arrived at 18:24 IST with an income-certificate request due January 15, 2027. The review update arrived at 18:32 IST. Supabase confirmed two events, two corresponding receipts, two notifications and one task. All times below can be displayed in the browser’s local timezone. The remote rescan check is recorded separately in the [test report](GMAIL_TRACKING_TEST_REPORT.md). The [source registry](GMAIL_TRACKING_ARCHITECTURE.md#communication-sources-in-this-checkout) documents coverage.

1. Complete [Gmail setup](GMAIL_SETUP.md), including the database migration, external test audience, dedicated recipient, separate controlled sender, and a 45-second poll interval. Start FastAPI on 8012 and React on 5174. Keep optional n8n email workflows inactive on a shared project.
2. In Chrome, sign into the dedicated AidFlow account. Complete the package walkthrough above through **Ready for Government Submission** using synthetic documents and the PM-JAY package. For a real application the citizen now submits on the official portal. Keep the sandbox rehearsal off government systems.
3. In **Applications**, authorize the dedicated recipient using **Connect Gmail**. Check that the backend reports the correct connected email, automatic tracking enabled and a successful sync timestamp.
4. Open the dedicated package. In **Gmail application tracking**, enter a fresh synthetic reference, for example `DEMO-REVIEW-4821`, and choose **Link reference**. This operation records no status. Keep the detail page open and visible.
5. From the **separate configured controlled sender**, send the dedicated recipient a new plain-text email. Use exactly this subject and body, substituting the same reference. Remove the sender's automatic signature and quoted history.

   **Subject** · `[AidFlow Sandbox] Application update`

   ```text
   Scheme: ayushman-bharat-pmjay
   Reference: DEMO-REVIEW-4821
   Status: Documents required
   Document required: Income certificate
   Deadline: 2027-01-15
   ```

6. Wait for delivery, the configured polling interval and the detail page's next five-second refresh. Leave **Sync Now** and the webhook helper unused. Expect **Query Raised** with **Sandbox demonstration via Gmail**. Show the income-certificate request and its deadline in Checklists. Use a fresh future deadline for subsequent rehearsals if needed.
7. Send a second new message with the same exact subject, scheme and reference. Set the status line to `Status: Under review` and omit the document and deadline lines. Wait for automatic retrieval. Show **Under Government Review**, both dated timeline entries and both sandbox notifications.
8. Refresh Chrome. Confirm that the timeline still shows the event. With authorized database access, substitute the **internal application UUID** from the detail page URL in these read-only queries. Confirm the receipt and corresponding notification. Only project staff should run database queries.

   ```sql
   select status, source, occurred_at,
          gmail_details->>'received_at' as received_at
   from public.application_events
   where application_id='<application-uuid>' and source='gmail_sandbox';

   select e.status, m.disposition, count(*) as receipts
   from public.application_events e
   join public.gmail_messages m on m.application_id=e.application_id
     and m.message_id=e.gmail_details->>'message_id'
   where e.application_id='<application-uuid>' and e.source='gmail_sandbox'
   group by e.status,m.disposition;

   select i.title,i.due_date from public.checklist_items i
   join public.application_events e on e.id=i.gmail_event_id
   where e.application_id='<application-uuid>' and e.source='gmail_sandbox';

   select title, is_read, sent_at from public.notifications
   where metadata->>'application_id'='<application-uuid>' and metadata->>'source'='gmail_sandbox';
   ```

9. For **same-message replay**, first note the event, checklist and notification counts. On this dedicated test connection only, have the project operator request a bounded rescan with the statement below. This resets the scan checkpoint only and keeps all processing receipts. Wait for the scheduled worker and a newer successful sync timestamp. Re-run the queries. The message ID still has one event and one corresponding notification. Sending another email produces a different Gmail ID; an otherwise identical status also exercises semantic deduplication.

   ```sql
   update public.gmail_connections set history_id=null, next_run=now()
   where user_id='<dedicated-aidflow-user-uuid>' and email='<dedicated-recipient-address>'
     and (lease_until is null or lease_until < now());
   ```

10. To demonstrate discovery, use a new DEMO reference in an `Application received` email with no prior link. In Applications, confirm the verified sandbox suggestion against a matching package or create an external tracking record. An unauthenticated message remains review-only.
11. Disconnect Gmail when finished. For a deletion demonstration on the dedicated account, use **Delete saved Gmail tracking history** and read the confirmation before proceeding. Record Google consent, Gmail retrieval, browser persistence and replay as verified only after observing each on the live system.
