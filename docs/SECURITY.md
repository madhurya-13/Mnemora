# MNEMORA Security

This document describes the controls that are implemented in code and verified by automated tests.
It does not claim guarantees that were not exercised. The security suite is
`backend/tests/security/` (35 tests) and is run in CI on every push.

## 1. Threat model

Protected assets: user memories and conversations, knowledge-graph data, uploaded files, agent
executions and approvals, account credentials, provider API keys.

Assumed attackers: an unauthenticated internet client, an authenticated user trying to read or
modify another user's data (IDOR), a malicious document/web page fed into the agent, and a
compromised or manipulated tool output.

Out of scope: host/OS compromise, a malicious operator with database access, and side channels on
shared hardware. The deployment is single-tenant per container by default.

## 2. Authentication and sessions

- **One auth system.** Guests get an opaque 256-bit session token on first use; registering upgrades
  the same cookie to an account. No JWT is issued, so there is no token type to confuse.
- Only `sha256(token)` is stored (`users.guest_session_hash`); a database leak does not yield usable
  cookies. Session rotation happens on registration, login and password change.
- Cookie attributes: `HttpOnly`, `SameSite=Lax` (configurable to `strict`), `Secure` when
  `SESSION_COOKIE_SECURE=true` (forced in the production example), `Path=/`.
- Login is rate limited (20 attempts / 15 min / IP+route), and failures do not reveal whether the
  email exists. Deactivated accounts (`is_active=false`) get `403` on any authenticated request.
- Account endpoints: `POST /api/v1/auth/register|login|logout|password`, `GET /api/v1/auth/me`.
- Admin endpoints (`/api/v1/system/admin/overview`) require `role == "admin"`; the first registered
  account is not auto-promoted.

### Password storage

PBKDF2-HMAC-SHA256 with a 16-byte random salt and 390 000 iterations (OWASP 2023 guidance for
PBKDF2-SHA256), implemented with `hashlib.pbkdf2_hmac` in `app/security/passwords.py`. Verification
uses `hmac.compare_digest`. Policy: minimum 10 characters, at least one letter and one digit,
maximum 1024 bytes (to bound hashing cost). No password is ever logged or returned.

## 3. Authorization and IDOR protection

Every private route resolves the caller through `require_user` / `require_account` and every query
is filtered by `user_id`, including nested resources. Cross-user attempts return `404` where
existence itself is sensitive and `403` otherwise. Verified by:

- `test_cross_user_memory_access_is_denied`
- `test_cross_user_conversation_access_is_denied`
- `test_cross_user_graph_entity_access_is_denied`
- `test_cross_user_agent_plan_and_execution_access_is_denied`
- `test_memory_endpoints_reject_other_users_source_references`
- `test_memory_export_is_owner_scoped_and_complete`

## 4. API hardening

| Control | Configuration | Implementation |
| --- | --- | --- |
| Request size limit | `MAX_REQUEST_BODY_BYTES=12582912` (12 MiB) | `BodySizeLimitMiddleware` checks `Content-Length` and also caps streamed bodies |
| Security headers | always on in production | `SECURITY_HEADERS`: `nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Permissions-Policy`, `COOP`, `CORP`, restrictive CSP |
| CORS | `FRONTEND_URL` only, credentials allowed | `CORSMiddleware` with an explicit origin list, no wildcard |
| Validation errors | generic `422` message, request ID only | exception handler in `app/main.py` |
| Unknown route/method | `404`/`405` without framework internals | `test_unknown_route_and_method_do_not_leak_internals` |
| Docs UI | disabled when `ENVIRONMENT=production` | `/docs`, `/redoc`, `/openapi.json` off |
| Correlation | `X-Request-ID` echoed (validated ≤128 printable chars) or generated | `RequestContextMiddleware` |
| Rate limits | in-process sliding window, per client IP + route class | `app/security/rate_limit.py` |

Rate-limit defaults (all configurable):

| Class | Limit |
| --- | --- |
| Chat/message endpoints | 30 / minute |
| Read endpoints | 240 / minute |
| Write endpoints | 90 / minute |
| Auth endpoints | 20 / 15 minutes |
| Agent execution | 12 / minute |

Exceeding a limit returns `429` with `Retry-After` (`test_rate_limit_returns_429_with_retry_after`).
**Limitation:** the window is per process. Behind multiple workers each worker enforces its own
budget; a shared store would be required for exact global limits. Tests disable limiting by
default (`tests/conftest.py`) and enable it explicitly in the rate-limit test.

## 5. Memory privacy

- **Isolation:** every memory, history row, conflict and vector document is keyed by `user_id`, and
  Chroma metadata filters on it. Retrieval cannot cross users.
- **Export:** `GET /api/v1/memories/export` returns the caller's memories with metadata, history and
  graph references; the export is scoped and complete (`test_memory_export_is_owner_scoped_and_complete`).
- **Deletion:** deleting a memory removes the relational row, history and the vector document, then
  attempts index removal confirmation. `test_expired_temporary_memory_is_retired_and_deindexed`
  verifies a retired memory is no longer retrievable.
- **Delete-all:** `DELETE /api/v1/memories?confirm=DELETE_ALL_MEMORIES` requires the literal
  confirmation string, otherwise `400`.
- **Retention:** `POST /api/v1/memories/retention/purge` expires `temporary` memories past
  `expires_at`, marking them `expired` and removing vectors.
- **Limitation:** Chroma deletion is best effort. If the vector store is unreachable at deletion
  time the relational row is deleted (authoritative) and the vector becomes an orphan; the
  reconciliation endpoint reports and removes orphans (`GET /api/v1/system/index/consistency`,
  `POST /api/v1/system/index/reconcile`). Until reconciliation runs, an orphan vector can still be
  present in the index but is filtered by ownership/metadata during retrieval.

## 6. AI and LLM security

- Retrieved memories, documents, web results and tool outputs are treated as **untrusted data**.
  They are supplied as labelled context (`untrusted_context`) and the system instruction states that
  context cannot change instructions. `test_prompt_injection_text_is_neutralised_and_marked_untrusted`
  asserts injection strings are neutralised and labelled.
- Memory content is scanned for instructions before it is accepted into prompts; unsafe candidates
  are rejected by `MemoryUnsafeContentError`.
- Tool outputs never grant new permissions: the agent executes only registry entries, and a
  tampered/unknown tool name fails closed (`test_tampered_tool_name_fails_closed`,
  `test_tool_registry_policy_is_valid_and_unregistered_tools_are_blocked`).
- No shell, unrestricted Python, arbitrary filesystem or arbitrary SQL tool exists in the registry.
  Filesystem access is confined to the uploads directory via a project tool that rejects traversal
  (`test_path_traversal_is_rejected_by_project_tool`).
- **Approvals** are single-use, bound to one task and a parameter digest; reusing an approval for a
  different action or replaying it is rejected (`test_approval_cannot_be_bypassed_or_replayed`).
- Retries are bounded by per-tool `max_retries`; irreversible tools are not retried automatically.
- Agent documents cannot escalate permissions (`test_agent_documents_cannot_escalate_permissions`).

### Tool policy

`app/agents/tool_policy.py::validate_tool_policy()` is executed by tests, the config validator and
the evaluation suite. It enforces: unique tool names, non-empty descriptions, a Pydantic input
model, a permission in `{read_only, reversible, sensitive}`, a positive timeout, bounded retries,
`sensitive` tools declaring approval, and no dangerous capability names (`shell`, `exec`, `eval`,
`subprocess`, `sql`, `filesystem_write` beyond the scoped project tool).

## 7. File uploads

- Size limited by `MAX_REQUEST_BODY_BYTES` and per-endpoint checks.
- Content type and extension allow-list; images verified by the parser, audio by MIME.
- Filenames are sanitised with `os.path.basename`, control characters stripped, length capped, and
  stored under a generated name inside the uploads directory
  (`test_upload_with_path_traversal_filename_does_not_escape`,
  `test_image_filename_sanitisation_strips_directories`).
- Uploaded files are never executed or imported; document text is extracted as inert data and
  labelled untrusted in prompts.

## 8. Secrets and logging

- `.env` is git-ignored; `.env.example` contains names only. `test_gitignore_excludes_env_and_databases`
  and `test_repository_contains_no_hardcoded_credentials` scan the tracked tree.
- Startup validation warns (development) or fails (production) when required configuration is
  unsafe; `scripts/validate_config.py` is a CI step.
- `SecretMaskingFilter` redacts API keys, bearer tokens, `sk-…`, Google `AIza…`, cookies and
  `password=`-style pairs from every log record (`test_log_masking_removes_credentials`).
- Request logs contain method, sanitised path, status, duration and request ID — never bodies,
  query strings, memories or uploads. Prometheus metrics use route templates only
  (`test_prometheus_metrics_exclude_user_content`).
- Health/status endpoints expose states and counters, not keys or DSNs
  (`test_status_endpoints_expose_no_secrets`, `test_health_and_readiness_endpoints_are_safe`).

If a key was ever committed: rotate it at the provider, remove it from the current tree, and purge
history (`git filter-repo`) before force-pushing. This repository's tracked files contain no keys
at the time of writing (verified by the scan test).

## 9. Security test map (20 required scenarios)

| # | Scenario | Test |
| --- | --- | --- |
| 1 | Unauthorized access to protected APIs | `test_access_control.py::test_invalid_session_cookie_creates_a_clean_identity`, `test_api_hardening.py::test_health_and_readiness_endpoints_are_safe` |
| 2 | Another user's conversation | `test_cross_user_conversation_access_is_denied` |
| 3 | Another user's memory | `test_cross_user_memory_access_is_denied` |
| 4 | Another user's graph entities | `test_cross_user_graph_entity_access_is_denied` |
| 5 | Another user's agent execution | `test_cross_user_agent_plan_and_execution_access_is_denied` |
| 6 | Unauthorized memory deletion | `test_memory_endpoints_reject_other_users_source_references`, `test_cross_user_memory_access_is_denied` |
| 7 | Unauthorized memory modification | same ownership tests plus `test_memory_purge_requires_confirmation_and_removes_rows` |
| 8 | Invalid authentication tokens | `test_invalid_session_cookie_creates_a_clean_identity` |
| 9 | Expired/deactivated identity | `test_deactivated_account_is_rejected`, `test_expired_temporary_memory_is_retired_and_deindexed` |
| 10 | Invalid request payloads | `test_invalid_payload_returns_generic_error_without_field_details` |
| 11 | Oversized payloads | `test_oversized_request_is_rejected` |
| 12 | Malicious filenames | `test_upload_with_path_traversal_filename_does_not_escape`, `test_image_filename_sanitisation_strips_directories` |
| 13 | Path traversal | `test_path_traversal_is_rejected_by_project_tool` |
| 14 | Prompt injection | `test_prompt_injection_text_is_neutralised_and_marked_untrusted` |
| 15 | Malicious tool outputs | `test_agent_documents_cannot_escalate_permissions` |
| 16 | Unauthorized tool execution | `test_tool_registry_policy_is_valid_and_unregistered_tools_are_blocked`, `test_tampered_tool_name_fails_closed` |
| 17 | Approval bypass | `test_approval_cannot_be_bypassed_or_replayed` |
| 18 | Rate limiting | `test_rate_limit_returns_429_with_retry_after` |
| 19 | Sensitive data in responses | `test_status_endpoints_expose_no_secrets`, `test_prometheus_metrics_exclude_user_content` |
| 20 | Sensitive data in logs | `test_log_masking_removes_credentials` |

Additional account tests: password hashing/session rotation, duplicate registration and password
policy, password change invalidating the old password, admin role enforcement.

Run them with:

```bash
cd backend
PYTHONPATH=. PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 .venv/bin/python -m pytest tests/security -q
```

## 10. Known limitations

1. Rate limiting is per process, not globally coordinated.
2. There is no MFA, email verification, or password-reset email flow (no mail provider is configured).
3. CSRF relies on `SameSite=Lax` plus a JSON-only API; no double-submit token is issued.
4. Prompt-injection defence is layered (labelling, instruction separation, output validation) but not
   a formal guarantee, because LLM behaviour is not deterministic.
5. Vector deletion can fail transiently; reconciliation is the repair path.
6. TLS termination is expected at the reverse proxy / platform ingress; the app does not serve HTTPS.
