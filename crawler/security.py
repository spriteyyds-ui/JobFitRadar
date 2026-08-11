"""日志和 URL 脱敏工具。

模块只处理字符串，不读取浏览器 Cookie，也不持久化任何凭证。
"""

from __future__ import annotations

import logging
import re
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

SENSITIVE_KEYS = {
    "token",
    "_signature",
    "access_token",
    "passport_app_access_token",
    "csrf",
    "csrf_token",
    "session",
    "sl_session",
    "cookie",
    "code",
    "recommendcode",
    "recommend_code",
    "external_referral_code",
}
REDACTED = "[REDACTED]"


def is_sensitive_key(key: str) -> bool:
    lowered = key.strip().lower()
    return lowered in SENSITIVE_KEYS or any(
        marker in lowered
        for marker in (
            "token",
            "signature",
            "csrf",
            "session",
            "cookie",
            "recommendcode",
            "recommend_code",
            "referral_code",
        )
    )


def sanitize_url(url: str) -> str:
    """对 URL 中的敏感查询参数脱敏，同时保留页面定位所需的普通参数。"""
    try:
        parts = urlsplit(url)
        query = [
            (key, REDACTED if is_sensitive_key(key) else value)
            for key, value in parse_qsl(parts.query, keep_blank_values=True)
        ]
        return urlunsplit(
            (parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment)
        )
    except (TypeError, ValueError):
        return sanitize_text(str(url))


_QUERY_RE = re.compile(
    r"(?i)([?&](?:token|_signature|access_token|passport_app_access_token|"
    r"csrf(?:_token)?|(?:sl_)?session|cookie|code|recommend(?:_?code)|"
    r"external_referral_code)=)([^&#\s]*)"
)
_KEY_VALUE_RE = re.compile(
    r"""(?ix)
    (
      ["']?
      (?:token|_signature|access_token|passport_app_access_token|
         csrf(?:_token)?|(?:sl_)?session|cookie|code|recommend(?:_?code)|
         external_referral_code)
      ["']?
      \s*[:=]\s*
    )
    (["']?)([^"',\s}\]]+)\2
    """
)
_COOKIE_HEADER_RE = re.compile(r"(?im)^(\s*cookie\s*:\s*).*$")


def sanitize_text(value: str) -> str:
    """脱敏普通日志文本、异常文本、JSON 片段和 Cookie 请求头。"""
    text = str(value)
    text = _QUERY_RE.sub(lambda match: f"{match.group(1)}{REDACTED}", text)
    text = _KEY_VALUE_RE.sub(
        lambda match: f"{match.group(1)}{match.group(2)}{REDACTED}{match.group(2)}",
        text,
    )
    return _COOKIE_HEADER_RE.sub(lambda match: f"{match.group(1)}{REDACTED}", text)


class RedactingFilter(logging.Filter):
    """在日志输出前统一脱敏消息和参数。"""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = sanitize_text(str(record.msg))
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    key: sanitize_text(value) if isinstance(value, str) else value
                    for key, value in record.args.items()
                }
            else:
                record.args = tuple(
                    sanitize_text(value) if isinstance(value, str) else value
                    for value in record.args
                )
        return True


def configure_logging(verbose: bool = False) -> logging.Logger:
    logger = logging.getLogger("job_finder")
    logger.setLevel(logging.DEBUG if verbose else logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        handler.addFilter(RedactingFilter())
        logger.addHandler(handler)
    return logger


def redact_mapping(mapping: dict[str, Any]) -> dict[str, Any]:
    """用于测试和诊断的递归脱敏，不应用于浏览器 Cookie 导出。"""
    result: dict[str, Any] = {}
    for key, value in mapping.items():
        if is_sensitive_key(key):
            result[key] = REDACTED
        elif isinstance(value, dict):
            result[key] = redact_mapping(value)
        elif isinstance(value, list):
            result[key] = [
                redact_mapping(item) if isinstance(item, dict) else item for item in value
            ]
        else:
            result[key] = value
    return result
