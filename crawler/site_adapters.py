"""公开招聘站点与 Hiring-Radar ATS 适配器。"""

from __future__ import annotations

import json
import logging
import random
import re
import time
import gzip
import http.cookiejar
import urllib.error
import urllib.request
from html import unescape
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit

from .feishu_api import CrawlResult, ResumeDataError
from .response_parser import deduplicate_by_id
from .security import sanitize_text
from .source_router import SourceSpec

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)


@dataclass(frozen=True)
class PageData:
    jobs: list[dict[str, Any]]
    count: int
    raw: dict[str, Any]


def company_from_page_title(title: str, fallback: str) -> str:
    value = unescape(title or "").strip()
    first = re.split(r"\s*[-|｜·—]\s*", value, maxsplit=1)[0].strip()
    cleaned = re.sub(
        r"(?:20\d{2}届?)?(?:校园|社会|人才|应届生)?招聘"
        r"(?:官网|网站|平台)?(?:.*)?$",
        "",
        first,
        flags=re.I,
    ).strip()
    return cleaned if 1 < len(cleaned) <= 40 else fallback


def _detect_public_page_company(spec: SourceSpec) -> str:
    if spec.kind not in {"moka", "beisen"}:
        return spec.company
    parts = urlsplit(spec.input_url)
    public_url = urlunsplit(
        (parts.scheme, parts.netloc, parts.path, "", "")
    )
    try:
        request = urllib.request.Request(
            public_url,
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml",
            },
        )
        # 仅用于处理公开页面的匿名自重定向；CookieJar 只存在内存，
        # 从不读取其中的值，也不会写入磁盘或日志。
        opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar())
        )
        with opener.open(request, timeout=30) as response:
            content = response.read(1_000_000).decode("utf-8", errors="replace")
        match = re.search(
            r"<title[^>]*>(.*?)</title>",
            content,
            flags=re.I | re.S,
        )
        if match:
            return company_from_page_title(match.group(1), spec.company)
    except Exception:
        pass
    return spec.company


def _post_json(
    url: str,
    body: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
    timeout: float = 30,
) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/json",
            "Content-Type": "application/json",
            **(headers or {}),
        },
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
        if response.headers.get("Content-Encoding", "").lower() == "gzip" or raw.startswith(
            b"\x1f\x8b"
        ):
            raw = gzip.decompress(raw)
        value = json.loads(raw.decode("utf-8-sig"))
    if not isinstance(value, dict):
        raise RuntimeError("岗位接口响应不是 JSON 对象")
    return value


def _write_page(
    path: Path,
    page: int,
    payload: dict[str, Any],
    *,
    spec: SourceSpec,
    page_size: int,
) -> None:
    path.mkdir(parents=True, exist_ok=True)
    envelope = {
        "_crawler": {
            "kind": spec.kind,
            "host": spec.host,
            "page": page,
            "page_size": page_size,
        },
        "response": payload,
    }
    target = path / f"page_{page:04d}.json"
    temporary = target.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(envelope, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    temporary.replace(target)


def _load_page(
    path: Path,
    page: int,
    *,
    spec: SourceSpec,
    page_size: int,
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
        "kind": spec.kind,
        "host": spec.host,
        "page": page,
        "page_size": page_size,
    }
    mismatches = [
        key for key, value in expected.items() if meta.get(key) != value
    ]
    if mismatches:
        raise ResumeDataError(
            f"断点文件与当前来源不匹配：{path.name} ({', '.join(mismatches)})"
        )
    return payload


def _crawl_pages(
    spec: SourceSpec,
    raw_pages_dir: Path,
    fetch: Callable[[int, int], PageData],
    parse_raw: Callable[[dict[str, Any]], PageData],
    *,
    page_size: int,
    logger: logging.Logger,
    max_pages: int = 100,
    sleep: Callable[[float], None] = time.sleep,
    random_uniform: Callable[[float, float], float] = random.uniform,
) -> CrawlResult:
    result = CrawlResult(mode=spec.kind)
    unique: dict[str, dict[str, Any]] = {}
    previous_ids: list[str] | None = None
    for page in range(1, max_pages + 1):
        last_error = ""
        page_data: PageData | None = None
        resumed_current = False
        page_path = raw_pages_dir / f"page_{page:04d}.json"
        if page_path.exists():
            try:
                page_data = parse_raw(
                    _load_page(
                        page_path,
                        page,
                        spec=spec,
                        page_size=page_size,
                    )
                )
                result.resumed_pages += 1
                resumed_current = True
            except (ResumeDataError, RuntimeError, ValueError) as exc:
                logger.warning("%s；将重新请求该页", sanitize_text(str(exc)))
        if page_data is None:
            for attempt in range(3):
                try:
                    page_data = fetch(page, page_size)
                    break
                except (
                    urllib.error.URLError,
                    TimeoutError,
                    OSError,
                    RuntimeError,
                ) as exc:
                    last_error = sanitize_text(str(exc))
                    if attempt < 2:
                        sleep(float(2**attempt))
        if page_data is None:
            result.failed_pages.append(page)
            result.errors.append(f"第 {page} 页失败：{last_error}")
            break
        if not resumed_current:
            result.requested_pages += 1
        result.server_count = page_data.count
        if not resumed_current:
            _write_page(
                raw_pages_dir,
                page,
                page_data.raw,
                spec=spec,
                page_size=page_size,
            )
        page_ids = [
            str(job.get("id") or "")
            for job in page_data.jobs
            if job.get("id")
        ]
        if previous_ids is not None and page_ids and page_ids == previous_ids:
            result.failed_pages.append(page)
            result.errors.append(
                f"第 {page - 1}、{page} 页岗位 ID 完全相同，已停止"
            )
            break
        for job in page_data.jobs:
            job_id = str(job.get("id") or "")
            if job_id and job_id not in unique:
                unique[job_id] = job
                result.source_pages[job_id] = page
        previous_ids = page_ids
        logger.info(
            "%s 第 %s 页：返回 %s，累计去重 %s/%s",
            spec.company,
            page,
            len(page_data.jobs),
            len(unique),
            page_data.count,
        )
        if len(unique) >= page_data.count or not page_data.jobs:
            break
        if not resumed_current:
            sleep(random_uniform(0.5, 1.5))
    if result.server_count is not None and len(unique) < result.server_count:
        if not result.errors:
            result.failed_pages.append(max_pages + 1)
            result.errors.append(f"达到最大页数 {max_pages}，仍未采集完整")
    result.raw_jobs = list(unique.values())
    return result.finalize()


def _parse_oppo(payload: dict[str, Any]) -> PageData:
    if payload.get("code") != 0:
        raise RuntimeError(str(payload.get("msg") or "OPPO 接口返回错误"))
    data = payload.get("data") or {}
    records = data.get("records") or []
    jobs = []
    for item in records:
        if not isinstance(item, dict):
            continue
        row = dict(item)
        row["id"] = str(item.get("idProjPosition") or item.get("id") or "")
        jobs.append(row)
    return PageData(jobs, int(data.get("total") or 0), payload)


def _oppo_page(spec: SourceSpec, page: int, size: int) -> PageData:
    return _parse_oppo(
        _post_json(
            "https://careers.oppo.com/openapi/position/pageNew",
            {
                "pageNum": page,
                "pageSize": size,
                "positionName": "",
                "projectList": [],
                "positionTypeList": [],
                "workCityCodeList": [],
                "shareId": "",
            },
            headers={"Origin": "https://careers.oppo.com"},
        )
    )


INOVANCE_PORTAL_ID = "019daf7d-4d1a-7634-87af-1f089498b6f2"


def _parse_inovance(payload: dict[str, Any]) -> PageData:
    if payload.get("code") not in {0, 200}:
        raise RuntimeError(str(payload.get("message") or "汇川接口返回错误"))
    data = payload.get("data") or {}
    records = data.get("records") or []
    jobs = []
    for item in records:
        if not isinstance(item, dict):
            continue
        row = dict(item)
        row["id"] = str(item.get("adId") or item.get("jobPostingId") or "")
        jobs.append(row)
    return PageData(jobs, int(data.get("total") or 0), payload)


def _inovance_page(spec: SourceSpec, page: int, size: int) -> PageData:
    return _parse_inovance(
        _post_json(
            "https://recruit.inovance.com/prod-portal-api/position/ad/search",
            {
                "pageNum": page,
                "pageSize": size,
                "keyword": "",
                "recruitTypes": [1],
                "sortBy": "recommended",
            },
            headers={
                "Origin": "https://recruit.inovance.com",
                "X-Portal-Id": INOVANCE_PORTAL_ID,
            },
        )
    )


def _parse_pdd(payload: dict[str, Any]) -> PageData:
    if payload.get("success") is not True:
        raise RuntimeError(str(payload.get("errorMsg") or "拼多多接口返回错误"))
    data = payload.get("result") or {}
    records = data.get("list") or []
    jobs = [dict(item) for item in records if isinstance(item, dict)]
    return PageData(jobs, int(data.get("total") or 0), payload)


def _pdd_page(spec: SourceSpec, page: int, size: int) -> PageData:
    return _parse_pdd(
        _post_json(
            "https://careers.pddglobalhr.com/api/careers/api/recruit/position/list",
            {"page": page, "pageSize": size},
            headers={"Origin": "https://careers.pddglobalhr.com"},
        )
    )


def _parse_baidu(payload: dict[str, Any]) -> PageData:
    if payload.get("status") != "ok":
        raise RuntimeError(str(payload.get("message") or "百度接口返回错误"))
    data = payload.get("data") or {}
    records = data.get("list") or []
    jobs: list[dict[str, Any]] = []
    for item in records:
        if not isinstance(item, dict):
            continue
        post_id = str(item.get("postId") or item.get("jobId") or "")
        jobs.append(
            {
                **item,
                "id": post_id,
                "title": item.get("name", ""),
                "company": "百度",
                "location": item.get("workPlace", ""),
                "dept": item.get("postType", "") or item.get("orgName", ""),
                "date": item.get("publishDate", "") or item.get("updateDate", ""),
                "description": item.get("workContent", ""),
                "requirement": item.get("serviceCondition", ""),
                "recruit_type": "校园招聘",
                "url": (
                    "https://talent.baidu.com/jobs/detail/GRADUATE/"
                    f"{post_id}"
                ),
            }
        )
    return PageData(jobs, int(data.get("total") or 0), payload)


def _baidu_page(spec: SourceSpec, page: int, size: int) -> PageData:
    from parsers.baidu import _request_page

    payload = _request_page(
        {
            "recruitType": "GRADUATE",
            "pageSize": min(size, 20),
            "keyWord": "",
            "curPage": page,
            "projectType": "",
        },
        retries=1,
    )
    return _parse_baidu(payload)


def _fetch_hiring_radar(spec: SourceSpec) -> tuple[list[dict[str, Any]], str]:
    import hiring_radar

    functions: dict[str, Callable[..., tuple[list[dict[str, Any]], str]]] = {
        "greenhouse": hiring_radar.fetch_greenhouse,
        "ashby": hiring_radar.fetch_ashby,
        "lever": hiring_radar.fetch_lever,
        "smartrecruiters": hiring_radar.fetch_smartrecruiters,
        "recruitee": hiring_radar.fetch_recruitee,
        "breezy": hiring_radar.fetch_breezy,
        "bamboohr": hiring_radar.fetch_bamboohr,
    }
    if spec.kind in functions:
        return functions[spec.kind](spec.slug)
    if spec.kind == "personio":
        return hiring_radar.fetch_personio(spec.slug, host=spec.host)
    if spec.kind == "workday":
        return hiring_radar.fetch_workday(
            spec.host, spec.tenant, spec.site, search="", pages=100
        )
    if spec.kind == "moka":
        from parsers.moka import fetch

        return fetch(spec.org_id, spec.site_id, spec.company, pages=100), "moka"
    if spec.kind == "beisen":
        from parsers.beisen import fetch

        return fetch(
            spec.slug,
            spec.company,
            pages=100,
            host=spec.host,
            portal_id=spec.portal_id,
            jobs_path=spec.jobs_path,
        ), "beisen"
    if spec.kind in {
        "bytedance",
        "tencent",
        "netease",
        "jd",
        "baidu",
        "unitree",
    }:
        module = __import__(f"parsers.{spec.kind}", fromlist=["fetch"])
        return module.fetch(pages=100), spec.kind
    raise RuntimeError(f"没有可用的 {spec.kind} 采集适配器")


def crawl_source(
    spec: SourceSpec,
    raw_pages_dir: Path,
    *,
    logger: logging.Logger,
) -> CrawlResult:
    if spec.kind == "oppo":
        return _crawl_pages(
            spec,
            raw_pages_dir,
            lambda p, s: _oppo_page(spec, p, s),
            _parse_oppo,
            page_size=100, logger=logger
        )
    if spec.kind == "inovance":
        return _crawl_pages(
            spec,
            raw_pages_dir,
            lambda p, s: _inovance_page(spec, p, s),
            _parse_inovance,
            page_size=100, logger=logger
        )
    if spec.kind == "pdd":
        return _crawl_pages(
            spec,
            raw_pages_dir,
            lambda p, s: _pdd_page(spec, p, s),
            _parse_pdd,
            page_size=100, logger=logger
        )
    if spec.kind == "baidu":
        return _crawl_pages(
            spec,
            raw_pages_dir,
            lambda p, s: _baidu_page(spec, p, s),
            _parse_baidu,
            page_size=10,
            logger=logger,
        )

    jobs, source = _fetch_hiring_radar(spec)
    if spec.kind == "moka":
        parts = urlsplit(spec.input_url)
        scope_hint = f"{parts.path}?{parts.query}#{parts.fragment}".lower()
        if "campus" in scope_hint or re.search(
            r"(?:^|[?&#/])iscampusjob=1(?:$|[&#/])",
            scope_hint,
        ):
            source_scope = "校园招聘"
        elif "intern" in scope_hint:
            source_scope = "实习"
        else:
            source_scope = "社会招聘"
        for job in jobs:
            job["_source_scope"] = source_scope
    for index, job in enumerate(jobs):
        if not job.get("id"):
            job["id"] = str(job.get("req_id") or f"{source}-{index + 1}")
    unique = deduplicate_by_id(jobs)
    result = CrawlResult(
        mode=spec.kind,
        detected_company=_detect_public_page_company(spec),
        server_count=len(unique),
        raw_jobs=unique,
        requested_pages=1,
    )
    _write_page(
        raw_pages_dir,
        1,
        {"source": spec.kind, "count": len(unique), "jobs": unique},
        spec=spec,
        page_size=len(unique) or 1,
    )
    return result.finalize()
