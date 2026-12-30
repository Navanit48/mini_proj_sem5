# Local setup and runtime profiles

Start with the [quick start](../README.md#getting-started). Use a clean shell and a disposable project. Exported variables can override local files. Never copy a deployed environment into a test checkout.

## Database and sign-in

1. Choose an isolated Supabase instance with Auth and Storage initialized. Run each [migration](../supabase/migrations) in ascending filename order in its SQL editor. Start with `001_initial_schema.sql` and finish with `20261210114628_gmail_tracking.sql`. Stop at the first error. Plain PostgreSQL lacks the Supabase roles, functions and schemas.
2. Check that the `documents` bucket is private and the catalogue contains seed schemes. In an existing project compare the applied SQL as well as version numbers. The [Gmail setup notes](gmail/setup.md) explain a historical version mismatch.
3. Use the same project URL and public anon or publishable key in both apps. Only FastAPI receives the service-role secret. Check email confirmation settings if a new account has no active session.
4. Run the API from `backend/` so Pydantic reads the intended `.env`. Start Vite from `frontend/`. Match the exact frontend origin, including port, in `CORS_ORIGINS`. Restart either process after changing its environment.

## Choose a runtime

| Profile | Entry point | Intended use |
|---|---|---|
| Local development | [API and Vite commands](../README.md#getting-started) | Two terminals and reload |
| Single origin | [Root Dockerfile](../Dockerfile) | Railway layout, one API process with in-app OCR |
| Development Compose | [docker-compose.yml](../docker-compose.yml) | Bind-mounted source and optional n8n |
| Scale rehearsal | [ops guide](../ops/README.md) | Separate test configuration, Redis, RQ, two replicas and Caddy |

For native OCR use the pinned [requirements](../backend/requirements.txt) with Python 3.12. Paddle and OpenCV need platform-specific wheels and system libraries. The root image includes the Linux graphics libraries, OpenMP and Poppler. Use it if native installation fails. First inference may need network access for model downloads and a writable cache. Use only synthetic files from [the walkthrough](review/walkthrough.md).

### Single-container smoke check

From the repository root, export the isolated project's HTTPS `SUPABASE_URL` and public `SUPABASE_ANON_KEY` in the shell. Export `SUPABASE_SERVICE_ROLE_KEY` separately for runtime. Supply values through a trusted local secret manager. The public values are compiled into the frontend.

```bash
docker build --build-arg SUPABASE_URL --build-arg SUPABASE_ANON_KEY -t aidflow-local .
docker run --rm -p 127.0.0.1:8000:8000 \
  -e SUPABASE_URL -e SUPABASE_ANON_KEY -e SUPABASE_SERVICE_ROLE_KEY \
  -e PORT=8000 -e GMAIL_SYNC_ENABLED=false aidflow-local
```

Stop any development server using the same port first. In another terminal check `curl -fsS http://127.0.0.1:8000/health`. Open `http://127.0.0.1:8000/schemes` directly. Expect the SPA to handle the route and require sign-in. Unknown API paths should return 404. Health checks confirm process availability only.

For Railway keep the root build context, default command, platform-supplied `PORT` and one replica. Use the actual HTTPS origin for CORS. The [entry point](../aidflow_server.py) serves `/api/v1` and a list of SPA routes. Rebuild when public values change. Multiple workers would each have their own OCR guard.

### Optional settings

- **Groq** uses `GROQ_API_KEY` and `GROQ_MODEL`. Leave the key blank for local extraction and deterministic responses. Review [data handling](../SECURITY.md) before enabling external inference.
- **Gmail** stays off for normal development. The [OAuth guide](gmail/setup.md) uses ports 5174 and 8012 and a dedicated consenting mailbox. Keep `GMAIL_SYNC_ENABLED=false` and use **Sync Now** when testing manually.
- **n8n** requires an independent `N8N_WEBHOOK_SECRET`. Follow the [workflow instructions](../n8n/README.md). Development Compose interpolates variables from the shell or an explicit `--env-file`. It mounts source directories, including local settings, at runtime. Use an isolated checkout.
- **Redis, RQ and telemetry** read process variables directly. Leave `REDIS_URL`, `OCR_QUEUE_URL` and `OTEL_EXPORTER_OTLP_ENDPOINT` unset in the single-container profile. A configured queue requires a running worker. The [operations guide](../ops/README.md) covers service boundaries, restore tests and local rollback.
