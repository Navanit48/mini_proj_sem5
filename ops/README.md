# AidFlow performance and reliability rehearsal

Keep the Railway production service on its existing branch until the rehearsal passes. No credentials belong in Git. Use synthetic accounts and files in an isolated Supabase project. Gmail sync remains off.

## Run locally

1. Run the existing backend tests with Python 3.12 and updated requirements, then run npm ci and npm run build under frontend.
2. Use a private, ignored `ops/.env.rehearsal` with only the test project's SUPABASE_URL, SUPABASE_ANON_KEY and SUPABASE_SERVICE_ROLE_KEY. Both Compose and rollout use this file. Start from a shell without exported Supabase variables, which override build arguments. Leave Gmail sync disabled. From the repo root run

       docker compose --env-file ops/.env.rehearsal -f ops/compose.yaml up --build -d
       curl -fsS http://127.0.0.1:8090/health

3. Sign in at http://127.0.0.1:8090. Check page 2 of Schemes, then type quickly, clear the search and retry a failed request. Toggle a checklist offline to exercise its existing rollback. Confirm separate users cannot read one another's records. Compare application details with list results, including terminal states and Gmail history. Check embedded relationships in an isolated database built from the current migrations.
4. Upload a synthetic PDF, trigger verification and check that the worker completes it. Test a stopped worker, expired claim and failed enqueue. The existing 15-minute stale claim recovery runs on subsequent reads. Use docker compose --env-file ops/.env.rehearsal -f ops/compose.yaml down to stop the stack.
5. With the stack healthy, run bash ops/rollout.sh api1 then api2 to replace the two local replicas in turn. A failed health check automatically retags the prior image and recreates that replica. Test a deliberately unhealthy build locally first. This does not roll back databases, the worker or a live Railway release.

## Checklist and release boundaries

- 1, 2, 5, 6. Optional REDIS_URL caches only authenticated access to the common, unfiltered active scheme catalogue for 60 seconds. Admin writes rotate its namespace. During an outage, stale results may survive until TTL. Search is debounced and cancellable. The UI requests six schemes at a time. Application list reads embed schemes, documents and events. Pending application transitions still require individual writes. Other lists retain existing limits.
- 3, 4. No photo elements found in the inspected pages. Preserve uploaded identity documents byte for byte. Only convert public site photography if introduced.
- 7–13. Production Docker builds precompress Vite JS and CSS. Check Content-Encoding with Accept-Encoding br, then repeat with br;q=0. Scheme cards have responsive placeholders, retry and filter reset. Page fade respects reduced motion. Checklist updates already use optimistic rollback.
- 14–19. Supabase manages password hashing. Never double hash passwords. Existing Bearer sessions and OAuth binding cookie remain. A full HttpOnly session migration would require a new CSRF and token refresh design. Keep the service role out of Vite and audit RLS separately. The existing profile-based admin guard protects latency statistics. Scheme search restricts PostgREST filter syntax. Login, registration and verification are throttled per normalized account or owner, with process-local fallback. Add ingress abuse protection before broad public use.
- 20–25. Local Caddy balances two API replicas. Supabase stores durable state. Configure a private REDIS_URL for shared limits and a separate private OCR_QUEUE_URL for durable jobs. The sample uses two logical DBs on one private Redis for development. Production queues need persistence, restricted access, and no eviction. Start python -m app.services.verification_queue with the same backend image and runtime settings before enabling OCR_QUEUE_URL in the API. Omit that variable to keep the existing background path. Redis failures open a 30-second cache/limiter circuit. Existing application submission IDs remain the retry key. No external paid replicas provisioned.
- 26. On a trusted machine with pg_dump, age and private PostgreSQL credentials, set PGHOST, PGDATABASE, PGUSER, BACKUP_DIR outside the repo and AGE_RECIPIENT to a recovery public key. Use .pgpass with restricted permissions. Schedule bash /absolute/path/ops/backup.sh from a daily cron job with that environment. Verify decryption and restore in an isolated project. Configure independent retention and off-site storage. This covers public schema only. Auth, object bytes and secrets require separate protection. No schedule installed.
- 27–32. API logs include only route template, method, status, duration and request ID in this middleware. Existing application logging needs separate review. Set OTEL_EXPORTER_OTLP_ENDPOINT to a trusted OTLP HTTP collector base URL for request spans. GET /api/v1/admin/latency gives a per-process rolling p95 of the last 1000 responses excluding post-response tasks. Aggregate histograms externally across replicas. Existing Axios and database timeouts remain. Run tests and exercise all providers before release. No external collector, alert rule or production rollback automation has been enabled.

## Restore rehearsal

Use a disposable PostgreSQL target. Prepare the Supabase roles, Auth schema, referenced user IDs and extensions first. The public-schema archive excludes those dependencies. On PostgreSQL 17 a fresh database already has a public schema. When restoring into that empty schema, omit just its creation from the archive list. Keep the restore list private and use the recovery identity only on a trusted machine.

```bash
set -euo pipefail
umask 077
list=$(mktemp)
trap 'rm -f "$list"' EXIT
age -d -i "$AGE_IDENTITY" "$ARCHIVE" | pg_restore -l | grep -v ' SCHEMA - public ' > "$list"
age -d -i "$AGE_IDENTITY" "$ARCHIVE" | pg_restore -L "$list" --exit-on-error --no-owner -d "$RESTORE_DATABASE"
```

Compare record counts and representative records with the source. Check owners and permissions separately before relying on the restored database.
