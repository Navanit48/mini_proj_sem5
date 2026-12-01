# AidFlow n8n workflows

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
4. In n8n, open each workflow and attach your own credentials: an SMTP account to the **Send email** nodes, and an IMAP account to **Portal email arrives** in workflow 02. Then switch the workflow to Active.

Workflow 03 uses a Wait node, so keep the `n8n_data` volume; waiting executions are stored there.

## Try workflow 02 without any email account

```bash
curl -X POST http://localhost:5678/webhook-test/aidflow-status-inbound \
  -H 'Content-Type: application/json' \
  -d '{"subject":"Application update","text":"Application AF2026ABC123 is now under verification. Acknowledgement No: PMK/2026/778899"}'
```

Use the real application code shown in AidFlow. Click **Listen for test event** on the webhook node first. After activating the workflow, use `/webhook/` instead of `/webhook-test/`.

## Limits

- The parser reads wording such as "approved", "rejected", "under verification" and "additional documents required". A message in another style may not be recognised; it is then ignored, not guessed.
- A portal email must contain the AidFlow application code or the acknowledgement number you recorded, otherwise AidFlow cannot tell which application it belongs to.
