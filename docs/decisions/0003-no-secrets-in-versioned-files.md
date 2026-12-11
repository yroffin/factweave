# ADR 0003: No secrets in versioned files

Status: accepted (2026-12-09)

## Context
Part of the code is written by AI agents, which tend to hard-code values "to make it
work": a database password in a config file, an API key in a test, a token in an
example. A committed secret stays in the Git history even after it is deleted, and
spreads to every clone, fork and mirror.

## Decision
No credential may appear in any file tracked by Git: code, configuration, tests,
documentation, scripts, fixtures, Kubernetes manifests, docker-compose, CI.

This covers, among others: passwords, API keys, tokens (OAuth, long-lived JWT,
personal access tokens), SSH/TLS private keys, connection strings containing a
password, webhook secrets, cloud credentials.

Secrets are only provided at runtime:
- locally: a `.env` file, listed in `.gitignore`;
- in CI (when CI exists): protected and masked variables of the CI platform;
- in k8s deployment: the platform's secrets (Kubernetes Secret, or a secret encrypted
  with SOPS / External Secrets if the manifest must be versioned).

The repository only contains a `.env.example` listing every variable name. Secrets get
the explicit dummy value `CHANGE_ME`; non-secret variables may show their default.

## Enforcement
- `.gitignore` contains at least: `.env`, `.env.*` (except `.env.example`), `*.pem`,
  `*.key`, `secrets/`.
- A pre-commit hook runs a secret scanner (gitleaks) and blocks the commit when it
  finds something.
- When CI exists, it runs the same scan on every merge request; a failure blocks the
  merge. Until then, the pre-commit hook is the only automated check.
- The code reads secrets from environment variables only, and fails at startup with
  a clear message when a required variable is missing (never a default value holding
  a real secret).

## If a secret is committed anyway
1. Treat the secret as compromised: revoke and regenerate it immediately. This is
   the step that matters.
2. Remove the value from the code and replace it with a variable.
3. Rewrite the history (git filter-repo) only if the repository has not been shared;
   otherwise rotation is enough and rewriting is optional.

## Consequences
- Safer: the repository can be made public or shared without a prior audit.
- A little more setup: every new developer or environment must create its `.env`
  from `.env.example`.
- Scanner false positives are handled with a versioned allowlist (`.gitleaks.toml`),
  never by disabling the hook.
