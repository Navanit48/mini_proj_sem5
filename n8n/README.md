# AidFlow n8n workflows

The consent-based Gmail polling worker runs in FastAPI independently of all three optional workflows. Gmail OAuth credentials stay in the backend. See [Gmail setup](../docs/gmail/setup.md).

Three workflows connect AidFlow to email. FastAPI holds the data and rules; n8n only schedules, sends and listens.

| File | Trigger | What it does |
| --- | --- | --- |
| `01-deadline-reminders.json` | Daily 9:00 | Gets unfinished checklist items due in 7 days, emails each user, reports back to `/webhooks/n8n/reminder-sent`. |
| `02-status-ingestion.json` | Portal email (IMAP) or `POST /webhook/aidflow-status-inbound` | Sends the text to `/webhooks/n8n/parse-status`, which finds the status and acknowledgement number and updates the application timeline. |
| `03-stuck-application-nudge.json` | Daily 10:00 | Emails users whose application has not moved for 7 days, waits 3 days, checks again, and sends a second nudge only if it is still stuck. |

## Set up

1. Put these in the root `.env` used by `docker-compose.yml`:
   ```env
   N8N_WEBHOOK_SECRET=<long-random-string>   # must match backend/.env
   AIDFLOW_FROM_EMAIL=aidflow@yourdomain.com
   ```
2. Start everything: `docker compose up --build`, then open http://localhost:5678.
3. Import the workflows once:
   ```bash
   docker compose exec n8n n8n import:workflow --separate --input=/workflows
   ```
4. For workflow 02, attach a **Header Auth** credential to **Forwarded message (Webhook)**. Set its name to `x-aidflow-inbound` and its value to a fresh secret. Use a separate secret for the workflow's backend connection.
5. Activate only workflow 02 for the demo. Leave its IMAP trigger disabled. For a deployment using real messages, configure a dedicated mailbox fed by an authorized, authenticated department source before enabling IMAP.
6. Workflows 01 and 03 require SMTP credentials. Their recipient expressions use real account emails. Test on an isolated project with a controlled mail sink. Workflow 03 stores waiting executions in the persistent n8n volume.

For a labeled event on a demo package, follow [the final review walkthrough](../docs/review/walkthrough.md). Use `python review_status_event.py --n8n AF...` from the backend directory with its venv active. The active webhook accepts the inbound credential and the workflow sends the backend secret separately.

## Limits

- The parser reads wording such as "approved", "rejected", "under verification" and "additional documents required". A message in another style may not be recognised; it is then ignored, not guessed.
- A portal email must contain the AidFlow application code or the acknowledgement number you recorded, otherwise AidFlow cannot tell which application it belongs to.
