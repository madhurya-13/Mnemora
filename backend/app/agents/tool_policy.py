"""Executable security policy for the agent tool registry.

The policy is validated at startup and exposed for tests. It encodes the rules
documented in ``docs/SECURITY.md`` so a future tool cannot be registered with a
dangerous shape (unbounded timeout, unvalidated input, silent side effects).
"""

from __future__ import annotations

import logging

from app.agents.tool_selector import TOOL_BY_TASK_TYPE
from app.agents.tools.registry import registry
from app.config import settings

logger = logging.getLogger(__name__)

ALLOWED_PERMISSIONS = {"read_only", "reversible", "sensitive"}
MAX_ALLOWED_TIMEOUT_SECONDS = 120.0
MAX_ALLOWED_ATTEMPTS = 6


def validate_tool_policy() -> list[str]:
    """Return a list of policy violations. An empty list means the registry is safe."""
    issues: list[str] = []
    for spec in registry.all():
        if spec.permission not in ALLOWED_PERMISSIONS:
            issues.append(f"{spec.name}: unknown permission '{spec.permission}'.")
        if not issubclass(spec.input_model, object) or not hasattr(spec.input_model, "model_validate"):
            issues.append(f"{spec.name}: input model is not a Pydantic model.")
        if spec.timeout > MAX_ALLOWED_TIMEOUT_SECONDS:
            issues.append(f"{spec.name}: timeout {spec.timeout}s exceeds the policy maximum.")
        if spec.attempts > MAX_ALLOWED_ATTEMPTS:
            issues.append(f"{spec.name}: attempts {spec.attempts} exceed the policy maximum.")
        if spec.permission == "sensitive" and not spec.side_effects:
            issues.append(f"{spec.name}: sensitive tools must declare side_effects=True.")
        if spec.permission == "read_only" and spec.side_effects:
            issues.append(f"{spec.name}: read-only tool declares side effects.")
    for task_type, tool_name in TOOL_BY_TASK_TYPE.items():
        if registry.get(tool_name) is None:
            issues.append(f"task type '{task_type}' maps to unregistered tool '{tool_name}'.")
    if settings.agent_max_tool_retries > MAX_ALLOWED_ATTEMPTS:
        issues.append("AGENT_MAX_TOOL_RETRIES is above the policy maximum.")
    if not settings.agent_max_execution_seconds:
        issues.append("An execution time budget must be configured.")
    return issues


def log_policy_status() -> list[str]:
    issues = validate_tool_policy()
    if issues:
        logger.error("Agent tool policy violations: %s", "; ".join(issues))
    else:
        logger.info("Agent tool policy valid for %d registered tools.", len(registry.all()))
    return issues
