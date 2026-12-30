# Security and privacy

## Report a vulnerability privately

Use **Security → Report a vulnerability** on GitHub if available. Otherwise contact a maintainer privately through a verified profile. If no private channel is available, request one without disclosing the issue. Never post exploit details, account records, tokens or documents in a public issue.

Include the affected commit, impact, a minimal reproduction with synthetic data and any mitigation. Avoid probing the live service. If a secret is exposed, revoke or rotate it immediately and review access logs. Removing a file alone cannot revoke credentials.

## Trust boundaries

- Supabase Auth handles passwords. The web client stores a bearer session accessible to JavaScript. The HttpOnly OAuth binding cookie covers the Gmail authorization flow only.
- RLS limits client access. The backend service role bypasses it. Authenticate the caller and scope records, storage paths and signed URLs to their owner. Treat signed URLs as temporary credentials.
- OCR runs locally. When configured, Groq may receive masked OCR text, checklist context or assistant input. Masking recognizable Aadhaar numbers does not remove names, addresses or all identifiers. Use synthetic inputs and leave Groq disabled when external processing is inappropriate.
- Gmail uses separate read-only consent, encrypted refresh credentials and source checks. Disconnecting removes local connection data. Saved timeline events and related tasks may remain. See [Gmail data handling](docs/gmail/architecture.md).
- Keep secrets in ignored local configuration or runtime secret storage. Only public browser settings belong in `VITE_` variables or UI build arguments. Keep private documents outside Docker contexts and Git. Review application logs separately from structured request metadata.

The [verification report](TEST_REPORT.md) records local checks and gaps, including session storage, backup coverage and ingress protection.
