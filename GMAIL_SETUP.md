# Connect a dedicated Gmail account to AidFlow

The review uses the React frontend at `http://127.0.0.1:5174` and FastAPI at `http://127.0.0.1:8012`. These are explicit launch settings from the existing review guide. Both listener attempts were blocked inside the managed development session. Use the same hostname in Chrome, the frontend origin, CORS and the Google redirect. Mixing localhost with 127.0.0.1 breaks the browser binding.

## 1. Provision the database

The configured AidFlow project already has the Gmail schema. Supabase recorded the contents of `20261210114628_gmail_tracking.sql` as **20261210124334_gmail_tracking**. The SHA-256 of the stored SQL matches the local file. On this project, proceed directly to backend startup and browser consent. Preserve both version identifiers and the existing migration history.

For another deployment, verify its project and status transaction first. The installed Supabase CLI 3.4.0 defaults to a local target. After CLI login, use `supabase migration list --remote=<project-ref>` to inspect a specific remote and `supabase db push --remote=<project-ref> --skip-vault --dry-run` for a preview. Only execute a push when the preview lists exactly the intended pending migration. Where the repository and remote have different historical timestamps, compare names and SQL before making changes.

Read-only verification in the SQL editor:

```sql
select version, name,
       encode(sha256(convert_to(array_to_string(statements, E'\n'), 'UTF8')), 'hex') as sql_sha256
from supabase_migrations.schema_migrations where name='gmail_tracking';

select c.relname, c.relrowsecurity as rls_enabled,
       has_table_privilege('anon', c.oid, 'select,insert,update,delete') as anonymous_access,
       has_table_privilege('authenticated', c.oid, 'select,insert,update,delete') as citizen_access
from pg_class c where c.relnamespace='public'::regnamespace
  and c.relname in ('gmail_connections','gmail_oauth_states','gmail_messages');

select p.oid::regprocedure as rpc, not p.prosecdef as runs_as_invoker,
       has_function_privilege('service_role',p.oid,'execute') as backend_execute,
       has_function_privilege('anon',p.oid,'execute') as anonymous_execute,
       has_function_privilege('authenticated',p.oid,'execute') as citizen_execute
from pg_proc p where p.pronamespace='public'::regnamespace
  and p.proname in ('gmail_connect','gmail_claim','gmail_link','gmail_ingest','gmail_pending','gmail_forget');
```

Expect one migration with SQL hash `a5820f7479f1c6649b9bb025a0fc1ba165cc889921c34c0761c2988d3db07a89`, three RLS-enabled tables and six invoker functions. Both client roles have false access checks; all six backend execution checks are true.

## 2. Configure Google Cloud

1. Sign into Google Cloud Console with the account that owns the demonstration project. Use the project selector, choose **New project**, name it, create it and select it.
2. In **APIs & Services → Library**, enable **Gmail API** for this project. [Gmail API library](https://console.cloud.google.com/apis/library/gmail.googleapis.com)
3. Open **Google Auth Platform → Branding**. Complete **Get started** if prompted. Set the app name to AidFlow AI, provide the support email and developer contact. Use your own privacy-policy and homepage URLs when publishing. [Google Auth Platform setup](https://developers.google.com/workspace/guides/configure-oauth-consent)
4. Under **Audience**, choose **External** for a personal Gmail test account, leave the publishing status **Testing**, and add the exact dedicated recipient Gmail address under **Test users**. Internal audience is for eligible users of the owning Workspace organization. A Workspace administrator may restrict Gmail API access.
5. Under **Data Access → Add or remove scopes**, add `https://www.googleapis.com/auth/gmail.readonly`. Gmail metadata access cannot read the text needed for classification and does not support the message search used here. This read-only scope permits mailbox-wide reading. AidFlow limits its own queries and never requests send, modify, delete or offline SMTP credentials. [Gmail scope reference](https://developers.google.com/workspace/gmail/api/auth/scopes)
6. Under **Clients → Create client**, choose **Web application**. Add the exact **Authorized redirect URI** below. The server performs the exchange. The JavaScript origins field is unnecessary for this flow. [Web server authorization](https://developers.google.com/identity/protocols/oauth2/web-server)

   ```text
   http://127.0.0.1:8012/api/v1/gmail/callback
   ```

7. Copy the client ID and client secret into the ignored backend environment file or a backend secret manager. Google may show the full secret only at creation. Keep downloaded client JSON outside the checkout. Use separate clients and HTTPS URIs for production.

## 3. Configure this checkout

In `backend/.env`, retain the existing Supabase settings and set these values. Replace the two placeholders and supply an exact mailbox you control as the **sender**. Use a different account as the test recipient. Disable automatic signatures and quoting on the test message.

```dotenv
GOOGLE_CLIENT_ID=<web client ID>
GOOGLE_CLIENT_SECRET=<web client secret>
GOOGLE_REDIRECT_URI=http://127.0.0.1:8012/api/v1/gmail/callback
GMAIL_FRONTEND_ORIGIN=http://127.0.0.1:5174
CORS_ORIGINS=http://127.0.0.1:5174
GMAIL_SYNC_ENABLED=true
GMAIL_SYNC_INTERVAL_SECONDS=45
GMAIL_SANDBOX_SENDER=<exact controlled sender address>
GMAIL_SANDBOX_SCHEME=ayushman-bharat-pmjay
GMAIL_SOURCE_REGISTRY=
```

Generate the backend Fernet encryption key once. From the repository root, this command sets an empty or missing key in the ignored file without displaying it. Protect and back up this key separately from the database. All workers for the deployment need the same key.

```bash
cd backend
venv/bin/python - <<'PY'
from cryptography.fernet import Fernet
from dotenv import dotenv_values, set_key
from pathlib import Path

path = Path(".env")
if not dotenv_values(path).get("GMAIL_TOKEN_ENCRYPTION_KEY"):
    set_key(str(path), "GMAIL_TOKEN_ENCRYPTION_KEY", Fernet.generate_key().decode())
path.chmod(0o600)
PY
```

The example file defaults to polling disabled, with a 300-second interval when enabled. The worker enforces a 30-second minimum. Restart FastAPI after editing settings. Use the longer interval for routine deployment and monitor quota and backlog.

## 4. Start and authorize

From the repository root in **terminal one**:

```bash
cd backend
venv/bin/python -m pip install -r requirements.txt
CORS_ORIGINS=http://127.0.0.1:5174 venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8012 --no-access-log
```

From the repository root in **terminal two**:

```bash
cd frontend
VITE_API_BASE_URL=http://127.0.0.1:8012/api/v1 npm run dev -- --host 127.0.0.1 --port 5174 --strictPort
```

The installed backend venv and frontend node_modules were present on the review machine. On a fresh checkout follow the dependency installation in README first. Keep gateway request logs free of OAuth callback query strings and disable HTTP debug tracing. Deploy frontend and API on the same site with HTTPS in production.

1. Open `http://127.0.0.1:8012/health`, then open `http://127.0.0.1:5174` in Chrome. Log into **AidFlow** with the dedicated citizen account.
2. Open **Applications → Gmail application tracking**, read the disclosure, check the consent box and choose **Connect Gmail**. Select the dedicated Google test user and grant read access.
3. Google redirects to FastAPI and then back to Applications. React finishes the one-time handshake under the logged-in AidFlow session. Check the mailbox address and health. A successful authorization initially shows **Awaiting first sync**. Wait for a backend-confirmed timestamp.
4. Use the faculty walkthrough for the synthetic email, on-screen update and database checks. [Faculty review sequence](FINAL_REVIEW_DEMO.md#gmail-faculty-demonstration)

## Troubleshooting and production

| Observation | Action |
|---|---|
| redirect_uri_mismatch | Match the scheme, hostname, port, path and trailing slash setting exactly in Cloud Console and the backend. |
| access_denied, unverified-app restrictions or no test access | Check Audience, testing status, exact recipient and organization administrator policy. Use the normal consent flow. |
| Expired state or wrong AidFlow account | Return to the original browser and AidFlow account and start Connect again. A state lasts ten minutes. |
| Storage unavailable | Check project connectivity, the migration, service-role permissions and the encryption key. |
| Authorization expired or revoked | Choose Reconnect. External apps in Testing that request this Gmail scope ordinarily receive refresh tokens that expire after seven days. Other expiry and revocation conditions also apply. [Google token expiration](https://developers.google.com/identity/protocols/oauth2#expiration) |
| Healthy sync with no update | Check the actual sender, exact subject, reference, scheme, 30-day window, source format and review queue. Look for aligned receiver authentication in Gmail's Show original view. Attachment-bearing mail is held for review. |
| Rate limit or network error | Allow automatic backoff. The previous successful cursor and timestamp remain available. Sync Now schedules a recovery attempt under the same lease and backoff rules. |
| Disconnect could not confirm remote revocation | Local credentials are deleted. Remove AidFlow under Google Account third-party connections. [Account permissions](https://myaccount.google.com/connections) |

Public deployment with this restricted scope requires Google's restricted-scope review as applicable, accurate branding, verified domains, a published privacy policy, demonstrated need for the permission and compliance with Limited Use. Server-side storage or transmission of restricted data can require a security assessment. Confirm eligibility and current requirements with Google before inviting the public. AidFlow has no production Google verification result. [Restricted scope verification](https://developers.google.com/identity/protocols/oauth2/production-readiness/restricted-scope-verification) · [Google API Services User Data Policy](https://developers.google.com/terms/api-services-user-data-policy) · [Workspace developer policy](https://developers.google.com/workspace/workspace-api-user-data-developer-policy)

