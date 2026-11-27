"""Validate MNEMORA configuration without printing secret values.

Exit code 0 means the configuration parses and contains no obviously unsafe
production settings. Warnings that are expected in development do not fail.
"""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1] / "backend"
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app.config import settings  # noqa: E402
from app.agents.tool_policy import validate_tool_policy  # noqa: E402
from app.security.passwords import _iterations  # noqa: E402


def main() -> int:
    failures: list[str] = []
    warnings = settings.startup_warnings()
    print(f"environment: {settings.environment}")
    print(f"database backend: {'postgresql' if settings.database_url.startswith('postgresql') else 'sqlite'}")
    print(f"log format: {settings.log_format}")
    print(f"password iterations: {_iterations()}")
    for warning in warnings:
        print(f"warning: {warning}")
    if settings.is_production:
        if not settings.session_cookie_secure:
            failures.append("SESSION_COOKIE_SECURE must be true in production.")
        if settings.frontend_url.startswith("http://localhost"):
            failures.append("FRONTEND_URL must not be localhost in production.")
        if settings.rate_limit_enabled is False:
            failures.append("RATE_LIMIT_ENABLED must not be disabled in production.")
    policy_issues = validate_tool_policy()
    if policy_issues:
        failures.extend(policy_issues)
    for value, name in (
        (settings.google_api_key, "GOOGLE_API_KEY"),
        (settings.openai_api_key, "OPENAI_API_KEY"),
        (settings.agent_web_search_api_key, "AGENT_WEB_SEARCH_API_KEY"),
    ):
        if value and len(value) < 10:
            failures.append(f"{name} looks malformed (very short).")
    if failures:
        for failure in failures:
            print(f"error: {failure}")
        return 1
    print("configuration valid")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
