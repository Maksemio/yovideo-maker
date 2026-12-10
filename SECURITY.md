# Security Policy

## Reporting

Please do not open public issues for security problems. Email the maintainers
or use GitHub's private vulnerability reporting on this repository.
We aim to respond within 7 days.

## Threat model (local-first app)

- The backend binds to `127.0.0.1` only. An optional `STUDIO_API_TOKEN`
  protects write endpoints (`X-Studio-Token` header) — set it if you ever
  expose the port beyond your machine (not recommended).
- Secrets (Google OAuth client secret, refresh tokens) live in the macOS
  Keychain. Plaintext storage is refused unless you explicitly enable the
  `DEV_TOKEN_FILE` setting, which writes a `0600` file inside the local data
  directory.
- Retrieved web/RSS/CSV content is treated as **untrusted data**: it is
  parsed as data, never executed and never interpreted as instructions.
  LLM output is parsed as structured JSON with validation, never executed.
- `STRICT_FREE_MODE` (default on) makes silent paid-model fallback
  structurally impossible: a model is eligible only when its price is
  proven zero; unknown pricing is treated as paid and refused.

## Never commit

API keys, OAuth tokens, `.dev-tokens.json`, the `data/` directory, or
downloaded model weights. CI includes a secret scan over tracked files.
