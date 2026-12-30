# Contributing to AidFlow AI

Start with the [setup guide](README.md#getting-started) and [repository conventions](AGENTS.md). Use a topic branch, synthetic identities and a disposable database. Keep Gmail polling disabled. Report sensitive issues through the [security process](SECURITY.md).

## Before opening a pull request

- Keep changes in the owning layer. Add regression coverage for behavioral fixes. Check both the owner and a second account when changing access to records.
- Add new SQL in migration order. Keep deployed migrations intact. Include RLS, grants and ownership tests for user data.
- Register new frontend routes in both the React router and [the production entry point](aidflow_server.py). Check direct navigation and reload.
- Run the [backend tests and frontend build](README.md#testing) and `git diff --check`. For database changes also run the PGlite harness. State which checks you skipped.
- Use a concise imperative or Conventional Commit subject. Describe the user impact, reproduction, risks and rollback steps. Include sanitized screenshots for visible changes.

## Updating product previews

Capture the actual built UI at 1440 × 904 with synthetic responses. Use a generic citizen label, no email address, no real account identifiers and no uploaded document content. Check the dashboard, scheme discovery and analytics screens after loading. Inspect every pixel for sensitive details before replacing files in [docs/assets](docs/assets). Keep captures out of logs and issue attachments until reviewed.
