# AidFlow AI security review

30 December 2026 · `feature/aidflow-performance` · uncommitted changes on `24f67aa`

**Deployment verdict — NO-GO for an unconditional production release.** The changes passed local regression checks. Before a release, verify the deployed access policies, HTTPS and proxy behavior, recovery plan and dependency risk decisions below. No production control was verified in this review.

## Scope and evidence

Work ran in a disposable export without local environment files. Tests used synthetic data, mocked providers, an in-memory PostgreSQL database and an intercepted browser. The only external lookups were public documentation, dependency downloads and package advisories. No live application requests, hosted database operations, mailbox access, load testing or deployment. Gmail polling remained disabled. A worker unit test simulated scheduling with mock dependencies.

| Local verification | Result |
|---|---|
| Python 3.12 regression | 179 passed, one opt-in native Paddle test skipped, two dependency deprecation warnings. The 52 unittest cases are a subset with 51 passes and the same skip. |
| Focused [security tests](backend/tests/test_security.py) | 10 passed, covering headers, CORS, sanitized failures, RBAC, body limits, image and QR bounds, OAuth configuration, sync throttling and backup publication. |
| [PGlite harness](backend/tests/gmail_transactions.cjs) | All 14 unchanged migrations applied. Two synthetic owners saw only their own profiles, document rows, OCR outputs and private objects. Checked client write privileges, OAuth ownership, replay, disconnect and tracking deletion. Auth and Storage roles and functions were simulated. |
| Frontend | Clean npm install and production build passed. A synthetic service-role environment setting stopped the build without echoing its value. |
| Chromium | Checked public pages, anonymous redirect, ten protected paths, session restoration, a second account on reload, bearer attachment, no global token and logout. Used the app's HTTPS response policy with intercepted API and Supabase traffic. No observed CSP errors. The detail route used a missing-record fixture. |
| Integrity | No SQL migration, deployment setting or production data change. No commit or push. |

[Previous test evidence](TEST_REPORT.md) covers an earlier local GoTrue, PostgREST and Storage rehearsal. That evidence predates this patch. The current browser run did not repeat real token issuance, rotation or native OCR inference.

## Controls and changes

| Area | Verified or implemented locally | Remaining boundary |
|---|---|---|
| 1. Authentication and sessions | Supabase still validates access tokens and handles passwords. Backend auth clients disable session persistence and automatic refresh. The API client keeps its token out of the window global, checks destination origin and clears state on logout. Private views remount on account change. | Supabase browser sessions remain accessible to JavaScript. Logout cannot guarantee immediate revocation of issued access tokens. Review expiry, session revocation and email confirmation. |
| 2. RLS and isolation | Added two-owner SQL assertions for profile, document, OCR and object reads. Verified client roles lack direct profile and document mutation privileges. | The service role bypasses RLS. Hosted grants and any policies outside repository history need an independent check. |
| 3. Authorization | Admin latency access uses the database profile role. A synthetic citizen with admin metadata received 403. Profile updates reject unknown fields including role and owner. | Maintain owner predicates on every service-role read and write. Review admin provisioning separately. |
| 4. Storage | The documents bucket is private in the migration fixture. Server-generated paths use an owner folder. Ambiguous path delimiters are rejected before signing, deletion or verification. | Signed URLs currently last one hour. Anyone possessing a valid link may use it. Test hosted Storage separately from SQL policies. |
| 5. Gmail | Existing read-only consent, PKCE, ten-minute state, binding, encrypted verifier, authorization code and refresh token. Tightened endpoint validation. Tested wrong-key rejection, mock rotation and disconnect. | Keep the Fernet key apart from backups. Plan key migration or reconnection before rotation. Local disconnect and Google-side revocation can differ. |
| 6. Secrets | Vite rejects recognized secret settings, secret prefixes and non-anon Supabase JWT roles. The Docker build admits only the public frontend inputs. | Pattern checks cannot recognize every key. Review the built bundle and restrict build-time variables. |
| 7. Response headers | Added CSP, frame denial, MIME protection, no-referrer, device restrictions and one-year HSTS for HTTPS. The SPA restricts scripts to self and connections to self and the configured Supabase origin. | Inline styles remain for UI rendering. FastAPI interactive docs have a narrower frame and base policy only. Restrict their public availability as appropriate. |
| 8. CORS and CSRF | Explicit origins, methods and request headers. Unsafe API requests with an untrusted browser Origin receive 403. Same-host HTTPS works behind TLS termination. Bearer authorization remains required on private routes. | Requests without Origin rely on endpoint authentication. Validate forwarded host and scheme at trusted ingress. A future cookie-based session design would require fresh CSRF controls. |
| 9. Cookies | Tested the Gmail flow cookie with HttpOnly, SameSite=Lax, restricted path, bounded lifetime and Secure for an HTTPS callback. | Only the OAuth binding uses this cookie. Configure exact HTTPS URLs for deployed OAuth. |
| 10. Input and data access | Bounded auth fields, finite numeric fields, profile field allowlist, bounded validation output and generic errors. Reviewed typed PostgREST filters, RPC arguments and the restricted scheme search expression. | Review new dynamic filters and externally supplied links individually. This was a targeted code review. |
| 11. Uploads | Enforced declared and streamed request sizes, including queue mode. Default upload cap is 5 MiB plus 64 KiB multipart overhead. Other API writes allow 1 MiB. Added filename checks, PNG/JPEG metadata checks, still-image limits of 20 MP and 10,000 pixels per edge, repeated image checks on retrieval, bounded QR rendering and decompression. | Oversized or animated images now require conversion. The PDF signature prefix and bounded rendering are preliminary checks. No malware scanner. A single complex file may still exhaust resources. |
| 12. Rate limiting | Extended fixed-minute limits to uploads (20), assistant messages (30), checklist generation (15), Gmail authorization (10), manual sync (5) per owner and refresh (12) per token. Existing login, registration and OCR limits remain. Tested 429, Retry-After and independent owners. | Identifiers are hashed. Limits fall back to one process. They do not cover direct Supabase calls, distributed traffic or all pre-authentication body parsing. |
| 13. Logs and errors | Removed several exception traces and identifiers. Unexpected errors return generic responses before headers start. Structured failure events log exception type without provider details. Private API responses use no-store. | Verify reverse-proxy, SDK and platform logs separately. Never retain callback queries, signed links, message content or tokens. |
| 14. Dependencies | See audit results below. | Review the complete target image and native OCR dependency graph before release. |
| 15. Backup and recovery | Existing public-schema dump streams into age with a restrictive umask. Publication now uses a hard link to avoid overwriting an existing archive. Stubbed tests verified mode 0600, collision handling and cleanup after failure. | Backup filesystem must support hard links. No real pg_dump, encryption or restore repeated here. Auth, object bytes, key recovery and off-site retention require separate procedures. |
| 16. Retention and deletion | Reviewed object deletion, OCR cascade, application snapshots, conversation ownership and Gmail history removal. SQL tests confirmed disconnect removes messages and preserves events until explicit tracking cleanup. | Deleting a document can leave a package snapshot. No universal timed purge or complete account-erasure workflow was verified. No automatic deletion was enabled. |
| 17. Monitoring | Existing request IDs, route templates, status, duration and admin latency remain. Added structured origin, declared-size and unexpected-error events. | No production alert destination was configured. Early rejections can precede normal API telemetry. Monitor ingress as well as application logs. |

## Dependency audit

- `npm audit --package-lock-only` initially reported seven affected entries, one critical, four high and two moderate. Compatible fixes updated Vite, Axios, follow-redirects, semver and source-map-js. The remaining two entries required moving React Router DOM from 6 to **7.18.8**. The final audit reported **zero** entries. Validate this major upgrade with the real login and application flows in isolated staging before rollout.
- `pip-audit` checked 84 versioned entries from a fresh CI-style installation plus the two pinned Paddle packages. `pip check` passed for the installed CI environment. The audit returned [CVE-2026-137940 in Pillow 13.0.0](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9), with no fixed version listed by the tool. The application does not call ImageMath and accepts JPEG, PNG and PDF. This reduces direct exposure but does not establish safety for all transitive uses. Track a patched release and review the full Linux dependency set, including native Paddle transitives. No advisory was suppressed.

## Production configuration checklist

These items are **unverified in production**. Complete them under separate release authorization.

- [ ] Compare applied migrations, RLS, grants, private bucket settings, object policies and privileged functions with the reviewed schema. Repeat owner and non-owner checks in an isolated staging project.
- [ ] Confirm Supabase session expiry, refresh rotation, email confirmation, logout and recovery. Validate registration, cross-account switching, protected deep links, package submission and OCR using the candidate image and disposable data.
- [ ] Set explicit HTTPS CORS and callback origins. Restrict allowed hosts at ingress, trust only known proxy headers and verify HTTPS redirects, HSTS, CSP, no-store and OAuth cookie flags on the externally served responses.
- [ ] Keep the service role, Groq and Google secrets, encryption key, webhook secrets and backup identity in restricted runtime stores. Keep Gmail polling off. Review consent and data sharing before enabling any external processing.
- [ ] Keep one API process and replica for in-app OCR. Align proxy request size, timeout and rate limits with the app. Leave Redis, queue and telemetry endpoints unset unless independently secured.
- [ ] Review the Pillow finding, scan the final image and native packages, confirm current advisories, and record remediation or explicit risk acceptance.
- [ ] Define retention and erasure for uploads, OCR, profiles, application snapshots, email-derived data, assistant history, logs and backups. Test deletion reconciliation with synthetic records.
- [ ] Use verified database TLS with trusted CA material. Store encrypted archives on a private filesystem supporting hard links. Schedule independent Auth and object recovery, separate the recovery identity, and rehearse an isolated restore.
- [ ] Assign an alert owner. Baseline unexpected 401/403/413/429 and 5xx rates, origin denials, OAuth failures, OCR failures, memory pressure and missed backups. Verify delivery with a synthetic alert and document rollback responsibility.

## Guidance

[OWASP HTTP headers](https://cheatsheetseries.owasp.org/cheatsheets/HTTP_Headers_Cheat_Sheet.html) · [CSP](https://cheatsheetseries.owasp.org/cheatsheets/Content_Security_Policy_Cheat_Sheet.html) · [CSRF](https://cheatsheetseries.owasp.org/cheatsheets/Cross-Site_Request_Forgery_Prevention_Cheat_Sheet.html) · [File uploads](https://cheatsheetseries.owasp.org/cheatsheets/File_Upload_Cheat_Sheet.html) · [Logging](https://cheatsheetseries.owasp.org/cheatsheets/Logging_Cheat_Sheet.html) · [Supabase sessions](https://supabase.com/docs/guides/auth/sessions) · [RLS](https://supabase.com/docs/guides/database/postgres/row-level-security) · [Storage policies](https://supabase.com/docs/guides/storage/security/access-control)

For private disclosure instructions see [SECURITY.md](SECURITY.md).
