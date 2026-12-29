# AidFlow AI local performance and reliability report

**29 December 2026 · feature/aidflow-performance · Apple Silicon arm64**

The two-replica stack served **4,500 measured requests with zero observed errors** in the final two workload matrices. At 20 concurrent users the warm catalogue sustained 460.06 requests/s with 45.20 ms p95. Mixed reads sustained 332.13 requests/s with 86.82 ms p95. These are short local runs with simulated Auth and Storage. They cannot predict Railway capacity or hosted Supabase latency.

**32 checks** · 24 PASS · 5 PARTIAL · 1 BLOCKED · 2 NOT APPLICABLE · 0 FAIL

## Scope and isolation

- Reviewed AGENTS.md, ops/README.md and all 21 files in the initial diff from `origin/deploy/aidflow-railway` (48204ab) to the feature branch (0bd08f5). The final results include the fixes described below.
- Used a temporary Git export with the changed sources copied in, a fresh Python 3.12.16 environment and clean npm installs. Inspected environment filenames and variable names only. The original backend and frontend environment files were excluded. Compose and rollout now read the ignored `ops/.env.rehearsal`.
- Docker Engine 29.10.2, Compose 5.8.1, Node 24.24.0 and npm 11.21.3. The native Linux arm64 image passed pip check and imports of OpenCV, Paddle, PaddleOCR and PDFium. No emulation or version changes were needed. The worker ran as UID 10001.
- Used ops/compose.yaml with a temporary override for the isolated project, internal service network, local image tags and test services. Only Caddy published a host port on 127.0.0.1:8090. Two FastAPI replicas, RQ worker, Redis 7.4.12 with AOF and Caddy 2.11.9 ran alongside PostgreSQL 17.12, PostgREST 14.1 and a fixture server.
- Applied all 14 repository migrations to a new local database with stand-ins for Supabase Auth and Storage schemas and roles. Seeded 22 disposable identities, 30 active schemes including the migration seeds and 20 approved applications with document snapshots and Gmail-style events. The fixture handled synthetic bearer identities, rejected login/registration attempts, in-memory object storage and local OTLP capture. PostgREST used the service role. Separate SQL probes exercised authenticated RLS.
- The rehearsal used no production traffic, provider writes, Gmail polling, hosted infrastructure changes or deployment. Gmail sync was false on both replicas and the worker. The browser blocked non-loopback requests.

## Measurements

Each client ran one request at a time with no think time, a distinct synthetic identity and a shared HTTPX connection pool. A barrier started each group through Caddy after eight warmups per matrix. Times include response transfer and verification. Throughput uses wall time. Percentiles use nearest rank and were recomputed from individual samples. Memory shows separate peaks for api1 and api2 from cgroup v2 `memory.current` sampled every 50 ms inside each container. Peaks include the sampler and cache and may occur at different times.

| Workload | Users | Requests | p50 ms | p95 ms | p99 ms | Requests/s | Peak MiB api1 / api2 | Errors |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Catalogue | 1 | 100 | 8.76 | 47.92 | 48.58 | 38.53 | 101.1 / 101.2 | 0% |
| Catalogue | 5 | 500 | 43.18 | 46.87 | 48.22 | 114.06 | 115.8 / 110.7 | 0% |
| Catalogue | 10 | 1,000 | 43.47 | 45.80 | 47.71 | 227.90 | 103.5 / 103.3 | 0% |
| Catalogue | 20 | 2,000 | 42.92 | 45.20 | 49.46 | 460.06 | 114.5 / 114.6 | 0% |
| Mixed | 1 | 25 | 14.30 | 52.00 | 52.22 | 38.45 | 105.0 / 106.3 | 0% |
| Mixed | 5 | 125 | 44.38 | 86.39 | 87.50 | 103.76 | 106.4 / 107.9 | 0% |
| Mixed | 10 | 250 | 44.03 | 85.84 | 86.94 | 179.99 | 106.8 / 108.4 | 0% |
| Mixed | 20 | 500 | 44.45 | 86.82 | 94.19 | 332.13 | 108.7 / 111.9 | 0% |

The catalogue run used 100 GETs per user for page 1 with six schemes. Mixed traffic used 25 GETs per user split equally across pages 1 and 2, filtered scheme search, application list and current profile. Checks included HTTP 200, six scheme results and expected owners. Fault injections, warmups and diagnostic runs are excluded. The last frontend-only change was verified separately. The mixed one-user p99 is the largest of just 25 observations.

After the catalogue run Docker reported 449.36 MiB across eight containers, including both APIs (101.1 and 102.4 MiB), worker (27.06), Redis (11.85), Caddy (27.27), Postgres (72.58), PostgREST (82.93) and fixture (24.17). This is a point-in-time reading. No sustained soak, concurrent native OCR stress or memory-leak claim.

## Requirement results

The ops checklist groups several numbers together. The labels below assign the documented behaviors to those numbers. PASS means verified within the stated local scope.

| # | Requirement | Result | Evidence and limits |
|---:|---|---|---|
| 1 | Redis catalogue and invalidation | PASS | Two identities shared one database read. TTL measured 60 s. Create, update and soft delete changed the next read. Two searches made two database reads. |
| 2 | Debounce and cancellation | PASS | Typing six characters 24 ms apart made one search. Clearing a delayed search kept the restored first page visible. |
| 3 | Lazy-load public photos | NOT APPLICABLE | No photo elements in frontend screens. |
| 4 | Convert public photos | NOT APPLICABLE | Public assets contain an SVG favicon. No identity document conversion introduced. |
| 5 | Pagination | PASS | Six rows per UI page, 12 distinct across pages one and two, stable repeated reads, 422 above the API limit of 50. Other lists retain existing bounds. |
| 6 | Eliminate repeated application reads | PARTIAL | One real PostgREST request loaded 20 approved records, schemes, documents and events. Detail matched list and the private Gmail identifier was absent. Pending transitions still read and write per record. |
| 7 | Brotli delivery | PASS | Six entry assets totaled 232,816 encoded bytes versus 853,508 plain. Decoded bytes matched. Explicit br quality zero overrode wildcard. Vary present, authenticated API uncompressed. |
| 8 | Skeleton loaders | PASS | Chromium saw six placeholders and an accessible loading status while responses were delayed. |
| 9 | Optimistic updates | PASS | Checklist showed 1/1 immediately, disabled the pending toggle, reverted to 0/1 after simulated disconnect and retained 1/1 on retry. |
| 10 | Responsive layout | PASS | Chromium 161 at 360, 820 and 1440 px showed one, two and three columns. Main scroll and client widths matched at 354, 558 and 1178 px. |
| 11 | Empty state | PASS | No-match search showed the empty state. Show all returned to page one. |
| 12 | Error recovery | PASS | Forced 503 on page two, then Retry loaded page two. Delayed and failure scenarios used intercepted browser responses. |
| 13 | Transitions | PASS | Page fade active under normal motion and disabled under reduced motion. Scope is the new page fade. |
| 14 | Password hashing | BLOCKED | Supabase Auth owns password storage. Provider internals were unavailable to the local fixture. No application-side hash added. |
| 15 | Authentication | PARTIAL | Missing and rejected bearer identities got 401. All 40 concurrent profile reads across 20 identities matched. Successful provider login, refresh and revocation remain unverified. |
| 16 | Secure cookies | PARTIAL | HTTPS OAuth binding cookie test checked Secure, HttpOnly, SameSite=Lax, path, lifetime and no-store. Main sessions remain JS-accessible bearer sessions. |
| 17 | Secrets and private responses | PASS | No private canary or credential pattern in 18 plain web files. The vendor chunk contains a literal key prefix only. No environment or key files under /srv. Validation errors now omit raw inputs. API headers include private, no-store and request IDs. |
| 18 | RBAC and account isolation | PASS | Citizen got 403 on admin statistics and writes, admin got 200 on statistics. Profile input could not elevate role. Other owner got 404 on application, document and verification. SQL showed 20 vs 0 applications and events, one profile per user and no direct role update privilege. |
| 19 | Rate limits and search input | PASS | With alternating case, login attempt 13 and signup attempt 6 returned 429 with Retry-After. Verification attempt 11 returned 429. Punctuation-only full-text query returned no rows and 101 characters got 422. |
| 20 | Load balancing | PASS | Recovery probe sent ten requests split 5/5. Longer run logged 2,372 and 2,371 API events including functional probes. |
| 21 | Horizontal scale | PASS | Two independent replicas shared PostgreSQL, cache and limit counters. Tested up to 20 users locally. |
| 22 | Durable verification queue | PASS | Uploaded synthetic native-text PDF, stopped worker, sent two verification requests, saw one queued job. Restart completed extraction of 67 characters. A 16-minute claim expired on read. Failed enqueue returned 503 and retry completed. Scanned images and external AI were outside this probe. |
| 23 | Replica failure and recovery | PASS | Before fix 4/8 immediate reads returned 502. After fix 8/8 immediate and 6/6 later returned 200. First retry took 259 ms. Restarted replica rejoined rotation. |
| 24 | Circuit breaker | PASS | Six reads succeeded with Redis stopped, one warning per API. Four requests at 3.8 s made four upstream reads. At 31.21 s four requests used the restored cache without upstream reads. Local limiter fallback covered by regression test. |
| 25 | Idempotent submissions | PASS | Two simultaneous submissions and a retry returned 201 for the same ID with one package and one event per stage. Changed data and another owner got 409. Concurrent responses showed different stages as the workflow progressed. |
| 26 | Encrypted backup | PARTIAL | Real pg_dump and age produced a 105,986-byte archive with mode 0600. Decrypted restore matched 30 schemes, 20 applications and the ordered application-code checksum. Failed dump left no partial archive. No scheduling, off-site retention, Auth or object backup. |
| 27 | Structured logs | PASS | Parsed JSON events and matched response request ID, route template, method, status and duration. Probe ID and query canary absent. Checked API middleware only. |
| 28 | OpenTelemetry | PASS | Decoded OTLP HTTP protobuf batches locally, including application list 200 and templated scheme detail 404 spans without identifiers. No external collector. |
| 29 | Latency monitoring | PARTIAL | Admin endpoint reported 1,000 samples and 84.14 ms p95 on one replica. Rolling windows are per process. No cross-replica alerting. |
| 30 | Timeouts | PASS | Auth delay returned 503 at 5.01 s. A 33 s table lock caused a 503 in 30.05 s. Four concurrent health requests stayed below 8 ms and the admin endpoint returned 200 after unlock. Axios has a 90 s configured timeout, reviewed only. |
| 31 | Regression and builds | PASS | Initial 158 pytest tests passed. Final 162 passed including 44 unittest cases. Standalone PGlite Gmail transaction suite passed. npm ci, Vite production build (1.44 s), Docker builds and pip check passed. |
| 32 | Automated rollback | PASS | A deliberately unhealthy local image triggered rollback. Compared image IDs and checked both replicas healthy. Subsequent api1 and api2 rollouts passed. Used shorter health intervals in a disposable copy. No database or live rollback. |

## Fixes and retests

- Separated ops runtime configuration from backend/.env and excluded local npm caches from Docker contexts. The rehearsal used synthetic public build values and a separate internal fixture URL at runtime.
- Moved blocking Supabase calls in auth, scheme, application and document handlers and dependencies onto FastAPI's synchronous worker pool. Verification reuses a dedicated sessionless client and passes the caller's token on each request. Sign-in and refresh remain independent. During a stalled Auth call the worst of four health requests fell from 4,717.34 ms to 4.12 ms.
- Serialized scheme dates in JSON mode. Creating a dated scheme changed from 500 to 201. Editing the date, invalidation and deactivation passed through both replicas.
- Removed echoed validation inputs from 422 responses while retaining field locations and messages. Added regression coverage for malformed login, registration and refresh bodies, secure cookie attributes, dated admin writes and full route templates on included routers.
- Fixed the page indicator briefly advancing while previous cards were still selectable. Page changes now enter loading immediately. Chromium ran twice against the real local API at 390 px with an injected synthetic session and confirmed distinct pages, empty search and reset. The separate browser suite exercised delayed requests and offline rollback.
- Added passive failure handling and bounded Caddy retries for reads. Verified a stopped replica, recovery and deliberate rollback. Documented a restore procedure that skips duplicate creation of the public schema on an empty PostgreSQL target.

## Remaining risks

- Validate hosted sign-in, refresh, logout, real provider RLS grants and storage policies in a separate test project before release. Confirm the session model and CSRF requirements before considering HttpOnly auth cookies. The fixture does not verify JWT signatures.
- Separate production queue persistence from cache eviction. Cache invalidation during outages can leave stale results until TTL, and fallback limits are per process. Per-identity limits still need ingress protection. Validate scanned OCR, real provider timeouts and load from pending applications separately.
- Configure and rehearse retention, Auth and object recovery, cross-replica alerts and deployment rollback separately. Other existing application logs were outside the telemetry probe. Dependency warnings included Recharts 2.x deprecation and FastAPI's deprecated OpenTelemetry logs import.
- Rehearsal containers, project volumes, networks and locally generated image tags were removed. Docker dependency layers and package caches may remain. No production rollout was attempted.
