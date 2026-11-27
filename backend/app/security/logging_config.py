"""Structured logging with secret masking.

Every log record is JSON when ``LOG_FORMAT=json`` (recommended for production),
and readable text otherwise. A filter masks credential-shaped values so a
careless log statement cannot leak an API key or session token.
"""

from __future__ import annotations

import json
import logging
import re
import sys

from app.config import settings

# Each pattern keeps a non-secret prefix in group 1 so labels such as
# "bearer " or "password=" stay readable while the value is removed.
_SENSITIVE_PATTERNS = (
    re.compile(r"(?i)(\bsk-)([A-Za-z0-9_\-]{16,})"),
    re.compile(r"(AIza)([0-9A-Za-z_\-]{20,})"),
    re.compile(r"(?i)(bearer\s+)([A-Za-z0-9._\-]{12,})"),
    re.compile(r"(?i)((?:api[_-]?key|password|secret|token|authorization)\s*[=:]\s*)([^\s,;\"']{4,})"),
    re.compile(r"(?i)(session=)([A-Za-z0-9._\-]{12,})"),
)
_MASK = "[redacted]"


def mask_secrets(text: str) -> str:
    masked = text
    for pattern in _SENSITIVE_PATTERNS:
        masked = pattern.sub(lambda match: match.group(1) + _MASK, masked)
    return masked


class SecretMaskingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:
            return True
        masked = mask_secrets(message)
        if masked != message:
            record.msg = masked
            record.args = ()
        # Never forward exception text that could contain a credential.
        if record.exc_info and record.exc_info[1] is not None:
            if mask_secrets(str(record.exc_info[1])) != str(record.exc_info[1]):
                record.exc_info = None
        for key, value in list(record.__dict__.items()):
            if isinstance(value, str) and key not in {"msg", "levelname", "name", "pathname"}:
                record.__dict__[key] = mask_secrets(value)
        return True


class JsonFormatter(logging.Formatter):
    _RESERVED = {
        "name", "msg", "args", "levelname", "levelno", "pathname", "filename",
        "module", "exc_info", "exc_text", "stack_info", "lineno", "funcName",
        "created", "msecs", "relativeCreated", "thread", "threadName",
        "processName", "process", "message", "asctime", "taskName",
    }

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, object] = {
            "timestamp": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key in self._RESERVED or key.startswith("_"):
                continue
            if isinstance(value, (str, int, float, bool)) or value is None:
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info).splitlines()[:12]
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging() -> None:
    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    root = logging.getLogger()
    root.setLevel(level)
    for handler in list(root.handlers):
        root.removeHandler(handler)
    handler = logging.StreamHandler(sys.stdout)
    handler.addFilter(SecretMaskingFilter())
    if settings.log_format == "json":
        handler.setFormatter(JsonFormatter())
    else:
        handler.setFormatter(
            logging.Formatter("%(asctime)s %(levelname)s %(name)s :: %(message)s")
        )
    root.addHandler(handler)
    # The request logger is already structured; avoid double-emission.
    logging.getLogger("uvicorn.access").disabled = True
