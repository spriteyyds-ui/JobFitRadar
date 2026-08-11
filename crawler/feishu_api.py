"""无凭证飞书招聘列表接口采集。"""

from __future__ import annotations

import json
import logging
import random
import socket
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

from .response_parser import ResponseParseError, deduplicate_by_id, parse_job_response
from .security import sanitize_text
from .url_parser import PortalConfig

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


class DirectAPIStop(RuntimeError):
    """403、签名要求或接口结构变化时停止直接接口方案。"""


class TransientRequestError(RuntimeError):
    """可重试的网络错误。"""


class ResumeDataError(RuntimeError):
    """断点文件与当前任务不一致或已经损坏。"""


@dataclass
class CrawlResult:
    mode: str
    detected_company: str = ""
    server_count: int | None = None
    actual_count: int = 0
    unique_count: int = 0
    missing_count: int | None = None
    duplicate_count: int = 0
    failed_pages: list[int] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    resumed_pages: int = 0
    requested_pages: int = 0
    complete: bool = False
    raw_jobs: list[dict[str, Any]] = field(default_factory=list, repr=False)
    source_pages: dict[str, int] = field(default_factory=dict, repr=False)

    def finalize(self) -> "CrawlResult":
        unique = deduplicate_by_id(self.raw_jobs)
        self.actual_count = len(self.raw_jobs)
        self.unique_count = len(unique)
        self.duplicate_count = self.actual_count - self.unique_count
        self.missing_count = (
            max(self.server_count - self.unique_count, 0)
            if self.server_count is not None
            else None
        )
        self.complete = (
            self.server_count is not None
            and self.server_count == self.unique_count
            and not self.failed_pages
            and not self.errors
        )
        return self

    def summary(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("raw_jobs", None)
        data.pop("source_pages", None)
        return data


class FeishuAPIClient:
    def __init__(
        self,
        config: PortalConfig,
        timeout: float = 30.0,
        logger: logging.Logger | None = None,
    ) -> None:
        self.config = config
        self.timeout = timeout
        self.logger = logger or logging.getLogger("job_finder")
        self.ssl_context = ssl.create_default_context()

    def request_body(self, limit: int, offset: int) -> dict[str, Any]:
        # 仅发送已验证的最小字段集。部分租户会对未知/可选字段返回 405。
        body: dict[str, Any] = {
            "keyword": self.config.keyword,
            "limit": limit,
            "offset": offset,
            "job_category_id_list": list(self.config.category_ids),
            "location_code_list": list(self.config.location_codes),
            "subject_id_list": (
                [self.config.project_id] if self.config.project_id else []
            ),
            "recruitment_id_list": [],
            "portal_type": self.config.portal_type,
            "job_function_id_list": list(self.config.job_function_ids),
        }
        if self.config.portal_entrance:
            body["portal_entrance"] = self.config.portal_entrance
        if self.config.is_referral_share and self.config.referral_token:
            # 分享凭证只从内存中的输入 URL 读取，不写入断点、摘要或日志。
            body["referral_token"] = self.config.referral_token
        return body

    def request_headers(self) -> dict[str, str]:
        return {
            "User-Agent": USER_AGENT,
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Origin": f"https://{self.config.host}",
            # 部分分享接口会校验完整来源页。input_url 不会进入日志或持久化摘要。
            "Referer": self.config.input_url,
            "Portal-Channel": self.config.portal_channel,
            "Portal-Platform": "pc",
            "website-path": self.config.website_path,
            "Connection": "close",
        }

    def fetch_page(self, limit: int, offset: int) -> dict[str, Any]:
        request = urllib.request.Request(
            self.config.api_url,
            data=json.dumps(self.request_body(limit, offset)).encode("utf-8"),
            headers=self.request_headers(),
            method="POST",
        )
        try:
            with urllib.request.urlopen(
                request, timeout=self.timeout, context=self.ssl_context
            ) as response:
                content_type = response.headers.get("Content-Type", "")
                if "json" not in content_type.lower():
                    raise DirectAPIStop(
                        f"接口响应类型变化：{sanitize_text(content_type)}"
                    )
                payload = json.load(response)
        except urllib.error.HTTPError as exc:
            body = exc.read(1000).decode("utf-8", "replace")
            safe_detail = sanitize_text(body or str(exc.reason))
            if exc.code == 403 or "signature" in body.lower() or "签名" in body:
                raise DirectAPIStop(f"HTTP {exc.code}：接口要求签名或拒绝匿名访问") from exc
            if exc.code == 429 or 500 <= exc.code < 600:
                raise TransientRequestError(f"HTTP {exc.code}：{safe_detail}") from exc
            raise DirectAPIStop(f"HTTP {exc.code}：{safe_detail or '接口变化'}") from exc
        except (
            urllib.error.URLError,
            TimeoutError,
            socket.timeout,
            ssl.SSLError,
            ConnectionError,
        ) as exc:
            raise TransientRequestError(sanitize_text(str(exc))) from exc
        if not isinstance(payload, dict):
            raise DirectAPIStop("接口返回的 JSON 顶层不是对象")
        message = str(payload.get("message") or "")
        if payload.get("code") != 0 and (
            "signature" in message.lower() or "签名" in message
        ):
            raise DirectAPIStop(f"接口签名错误：{sanitize_text(message)}")
        return payload


FetchPage = Callable[[int, int], dict[str, Any]]
Sleep = Callable[[float], None]


def _page_path(raw_pages_dir: Path, page_number: int) -> Path:
    return raw_pages_dir / f"page_{page_number:04d}.json"


def _save_page(
    raw_pages_dir: Path,
    page_number: int,
    offset: int,
    limit: int,
    config: PortalConfig,
    payload: dict[str, Any],
    mode: str,
) -> None:
    raw_pages_dir.mkdir(parents=True, exist_ok=True)
    envelope = {
        "_crawler": {
            "page": page_number,
            "offset": offset,
            "limit": limit,
            "host": config.host,
            "project_id": config.project_id,
            "category_ids": list(config.category_ids),
            "location_codes": list(config.location_codes),
            "job_function_ids": list(config.job_function_ids),
            "keyword": config.keyword,
            "website_path": config.website_path,
            "portal_type": config.portal_type,
            "portal_channel": config.portal_channel,
            "mode": mode,
        },
        "response": payload,
    }
    path = _page_path(raw_pages_dir, page_number)
    temporary = path.with_suffix(".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        json.dump(envelope, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    temporary.replace(path)


def _load_page(
    path: Path,
    expected_page: int,
    expected_offset: int,
    limit: int,
    config: PortalConfig,
) -> dict[str, Any]:
    try:
        envelope = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ResumeDataError(f"断点文件无法读取：{path.name}") from exc
    meta = envelope.get("_crawler") if isinstance(envelope, dict) else None
    payload = envelope.get("response") if isinstance(envelope, dict) else None
    if not isinstance(meta, dict) or not isinstance(payload, dict):
        raise ResumeDataError(f"断点文件结构无效：{path.name}")
    expected = {
        "page": expected_page,
        "offset": expected_offset,
        "limit": limit,
        "host": config.host,
        "project_id": config.project_id,
        "category_ids": list(config.category_ids),
        "location_codes": list(config.location_codes),
        "job_function_ids": list(config.job_function_ids),
        "keyword": config.keyword,
        "website_path": config.website_path,
        "portal_type": config.portal_type,
        "portal_channel": config.portal_channel,
    }
    mismatches = [
        key for key, expected_value in expected.items() if meta.get(key) != expected_value
    ]
    if mismatches:
        raise ResumeDataError(
            f"断点文件与当前任务不匹配：{path.name} ({', '.join(mismatches)})"
        )
    return payload


def _append_posts(
    result: CrawlResult, posts: list[dict[str, Any]], page_number: int
) -> None:
    result.raw_jobs.extend(posts)
    for post in posts:
        job_id = str(post.get("id", ""))
        if job_id and job_id not in result.source_pages:
            result.source_pages[job_id] = page_number


def crawl_paginated(
    *,
    config: PortalConfig,
    fetch_page: FetchPage,
    raw_pages_dir: Path,
    limit: int = 10,
    max_retries: int = 3,
    min_delay: float = 0.5,
    max_delay: float = 1.5,
    sleep: Sleep = time.sleep,
    random_uniform: Callable[[float, float], float] = random.uniform,
    mode: str = "api",
    logger: logging.Logger | None = None,
) -> CrawlResult:
    if limit <= 0:
        raise ValueError("limit 必须大于 0")
    if max_retries <= 0:
        raise ValueError("max_retries 必须大于 0")
    logger = logger or logging.getLogger("job_finder")
    result = CrawlResult(mode=mode)
    page_number = 1
    offset = 0
    previous_ids: list[str] | None = None

    # 只接受从第 1 页开始的连续断点，避免静默跳过缺页。
    while _page_path(raw_pages_dir, page_number).exists():
        try:
            payload = _load_page(
                _page_path(raw_pages_dir, page_number),
                page_number,
                offset,
                limit,
                config,
            )
            parsed = parse_job_response(payload)
        except (ResumeDataError, ResponseParseError) as exc:
            result.failed_pages.append(page_number)
            result.errors.append(sanitize_text(str(exc)))
            return result.finalize()
        if result.server_count is None:
            result.server_count = parsed.count
        elif parsed.count != result.server_count:
            result.warnings.append(
                f"断点页 count 从 {result.server_count} 变化为 {parsed.count}"
            )
        if previous_ids is not None and parsed.ids == previous_ids and parsed.ids:
            result.failed_pages.append(page_number)
            result.errors.append(f"第 {page_number - 1}、{page_number} 页岗位 ID 完全相同")
            return result.finalize()
        _append_posts(result, parsed.posts, page_number)
        previous_ids = parsed.ids
        result.resumed_pages += 1
        if len(deduplicate_by_id(result.raw_jobs)) >= result.server_count:
            return result.finalize()
        page_number += 1
        offset += limit

    while True:
        payload: dict[str, Any] | None = None
        last_error = ""
        for attempt in range(1, max_retries + 1):
            try:
                payload = fetch_page(limit, offset)
                parsed = parse_job_response(payload)
                break
            except DirectAPIStop as exc:
                result.failed_pages.append(page_number)
                result.errors.append(sanitize_text(str(exc)))
                return result.finalize()
            except ResponseParseError as exc:
                result.failed_pages.append(page_number)
                result.errors.append(f"接口结构变化：{sanitize_text(str(exc))}")
                return result.finalize()
            except (TransientRequestError, OSError) as exc:
                last_error = sanitize_text(str(exc))
                if attempt < max_retries:
                    backoff = float(2 ** (attempt - 1))
                    logger.warning(
                        "第 %s 页第 %s 次请求失败，%.1f 秒后重试：%s",
                        page_number,
                        attempt,
                        backoff,
                        last_error,
                    )
                    sleep(backoff)
        if payload is None:
            result.failed_pages.append(page_number)
            result.errors.append(
                f"第 {page_number} 页重试 {max_retries} 次仍失败：{last_error}"
            )
            return result.finalize()

        parsed = parse_job_response(payload)
        result.requested_pages += 1
        if result.server_count is None:
            result.server_count = parsed.count
        elif parsed.count != result.server_count:
            result.warnings.append(
                f"采集期间 count 从 {result.server_count} 变化为 {parsed.count}，仍按第一页计数"
            )
        if previous_ids is not None and parsed.ids == previous_ids and parsed.ids:
            result.failed_pages.append(page_number)
            result.errors.append(f"第 {page_number - 1}、{page_number} 页岗位 ID 完全相同")
            return result.finalize()

        _save_page(
            raw_pages_dir,
            page_number,
            offset,
            limit,
            config,
            payload,
            mode,
        )
        _append_posts(result, parsed.posts, page_number)
        previous_ids = parsed.ids
        unique_count = len(deduplicate_by_id(result.raw_jobs))

        if unique_count >= result.server_count:
            return result.finalize()
        if not parsed.posts:
            result.failed_pages.append(page_number)
            result.errors.append(
                f"第 {page_number} 页为空，但仍缺少 {result.server_count - unique_count} 个岗位"
            )
            return result.finalize()

        page_number += 1
        offset += limit
        sleep(random_uniform(min_delay, max_delay))


def crawl_with_api(
    config: PortalConfig,
    raw_pages_dir: Path,
    *,
    limit: int = 10,
    logger: logging.Logger | None = None,
) -> CrawlResult:
    client = FeishuAPIClient(config, logger=logger)
    return crawl_paginated(
        config=config,
        fetch_page=client.fetch_page,
        raw_pages_dir=raw_pages_dir,
        limit=limit,
        mode="api",
        logger=logger,
    )
