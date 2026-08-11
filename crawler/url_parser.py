"""飞书招聘完整 URL 解析。"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from .security import sanitize_url


class URLParseError(ValueError):
    pass


@dataclass(frozen=True)
class PortalConfig:
    host: str
    project_id: str
    category_ids: tuple[str, ...]
    location_codes: tuple[str, ...]
    job_function_ids: tuple[str, ...]
    keyword: str
    website_path: str
    portal_type: int
    portal_channel: str
    portal_entrance: int
    source_url: str
    input_url: str = field(repr=False)

    @property
    def api_url(self) -> str:
        if self.is_referral_share:
            return f"https://{self.host}/api/v1/referral/sharing/search"
        return f"https://{self.host}/api/v1/search/job/posts"

    @property
    def is_referral_share(self) -> bool:
        path = urlsplit(self.input_url).path.rstrip("/").lower()
        return (
            self.portal_channel == "saas-referral"
            and path.endswith("/position/share")
        )

    @property
    def referral_token(self) -> str:
        if not self.is_referral_share:
            return ""
        query = parse_qs(urlsplit(self.input_url).query, keep_blank_values=True)
        return (query.get("token") or [""])[0]


def _infer_portal(path: str) -> tuple[str, int, str, int]:
    normalized = "/".join(segment for segment in path.split("/") if segment)
    lowered = normalized.lower()
    if lowered.startswith("referral/campus"):
        return "referral/campus", 6, "saas-referral", 1
    if lowered.startswith("referral/"):
        website_path = "/".join(normalized.split("/")[:2])
        return website_path, 6, "saas-referral", 1
    first = normalized.split("/", 1)[0] if normalized else "index"
    if first in {"position", ""}:
        first = "index"
    return first, 2, "saas-career", 0


def _numeric_values(query: dict[str, list[str]], *keys: str) -> tuple[str, ...]:
    values: list[str] = []
    for key in keys:
        for raw_value in query.get(key, []):
            for value in raw_value.split(","):
                value = value.strip()
                if not value:
                    continue
                if not value.isdigit():
                    raise URLParseError(f"{key} 参数必须是数字 ID")
                if value not in values:
                    values.append(value)
    return tuple(values)


def parse_recruitment_url(url: str) -> PortalConfig:
    try:
        parts = urlsplit(url.strip())
    except (AttributeError, ValueError) as exc:
        raise URLParseError("招聘 URL 格式无效") from exc
    if parts.scheme.lower() != "https":
        raise URLParseError("招聘 URL 必须使用 https")
    host = (parts.hostname or "").lower()
    if not host or "." not in host:
        raise URLParseError("招聘 URL 缺少有效域名")
    if not (host.endswith(".jobs.feishu.cn") or host == "jobs.feishu.cn"):
        raise URLParseError("当前只支持飞书招聘 jobs.feishu.cn 域名")
    query = parse_qs(parts.query, keep_blank_values=True)
    project_ids = _numeric_values(query, "project", "subject_id")
    project_id = project_ids[0] if project_ids else ""
    category_ids = _numeric_values(query, "category")
    location_codes = _numeric_values(query, "location")
    job_function_ids = _numeric_values(query, "functionCategory")
    keyword = (query.get("keywords") or query.get("keyword") or [""])[0].strip()
    website_path, portal_type, channel, entrance = _infer_portal(parts.path)
    return PortalConfig(
        host=host,
        project_id=project_id,
        category_ids=category_ids,
        location_codes=location_codes,
        job_function_ids=job_function_ids,
        keyword=keyword,
        website_path=website_path,
        portal_type=portal_type,
        portal_channel=channel,
        portal_entrance=entrance,
        source_url=sanitize_url(url),
        input_url=url,
    )


def for_full_crawl(config: PortalConfig) -> PortalConfig:
    """去除页面临时筛选，只保留招聘项目和浏览器所需的内存参数。"""

    parts = urlsplit(config.input_url)
    query = parse_qs(parts.query, keep_blank_values=True)
    for key in (
        "keywords",
        "keyword",
        "category",
        "location",
        "type",
        "job_hot_flag",
        "functionCategory",
        "tag",
    ):
        query.pop(key, None)
    flattened = [
        (key, value)
        for key, values in query.items()
        for value in values
    ]
    input_url = urlunsplit(
        (
            parts.scheme,
            parts.netloc,
            parts.path,
            urlencode(flattened),
            parts.fragment,
        )
    )
    return replace(
        config,
        category_ids=(),
        location_codes=(),
        job_function_ids=(),
        keyword="",
        source_url=sanitize_url(input_url),
        input_url=input_url,
    )


def with_page(url: str, page: int, limit: int) -> str:
    """更新浏览器分页参数，不打印或记录返回值。"""
    parts = urlsplit(url)
    query_pairs = parse_qs(parts.query, keep_blank_values=True)
    query_pairs["current"] = [str(page)]
    query_pairs["limit"] = [str(limit)]
    flattened = [
        (key, value)
        for key, values in query_pairs.items()
        for value in values
    ]
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(flattened), parts.fragment)
    )
