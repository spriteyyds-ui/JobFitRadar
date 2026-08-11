"""通用招聘网站 Playwright 兜底。

优先从页面的公开 JSON 响应、SSR 初始数据和 JSON-LD JobPosting 中识别
岗位。不会读取、打印或导出 Cookie，也不会尝试绕过验证码。
"""

from __future__ import annotations

import hashlib
import html
import json
import logging
import random
import re
import sys
import time
from copy import deepcopy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from .feishu_api import CrawlResult
from .response_parser import deduplicate_by_id
from .security import sanitize_text, sanitize_url
from .source_router import SourceSpec


class GenericBrowserError(RuntimeError):
    pass


def _navigation_failure_message(error: str) -> str:
    """把浏览器的本机网络策略错误转成可执行的诊断。"""

    if "ERR_NETWORK_ACCESS_DENIED" in error or "WinError 10013" in error:
        return (
            "当前网页服务进程没有外网访问权限"
            "（ERR_NETWORK_ACCESS_DENIED / WinError 10013）。"
            "请关闭本机结果服务，并从桌面快捷方式或普通命令行重新启动后重试。"
        )
    return f"招聘页连续 3 次打开失败：{error}"


@dataclass(frozen=True)
class CapturedJSON:
    payload: Any
    method: str
    headers: dict[str, str] = field(repr=False)
    url: str = field(repr=False)
    post_data: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class PageObservation:
    jobs: list[dict[str, Any]]
    count: int
    capture: CapturedJSON | None


ID_KEYS = (
    "id",
    "postId",
    "jobId",
    "job_id",
    "positionId",
    "idProjPosition",
    "idRecruitPosition",
    "projectPositionId",
    "adId",
    "jobPostingId",
    "requisitionId",
    "req_id",
    "reqId",
)
TITLE_KEYS = (
    "title",
    "name",
    "jobTitle",
    "jobName",
    "positionName",
    "postName",
    "adJobName",
)
DESCRIPTION_KEYS = (
    "description",
    "workContent",
    "jobDescription",
    "positionDesc",
    "projectPositionDesc",
    "adJobDetail",
    "responsibilities",
    "jobDuty",
    "content",
    "jd",
)
REQUIREMENT_KEYS = (
    "requirement",
    "serviceCondition",
    "jobRequirement",
    "positionRequire",
    "projectPositionRequire",
    "adJobRequirement",
    "qualifications",
    "requirements",
)
COUNT_KEYS = ("total", "totalCount", "count", "recordCount", "totalElements")
PAGE_KEYS = {
    "page",
    "pageno",
    "pagenum",
    "pageindex",
    "current",
    "curpage",
}
OFFSET_KEYS = {"offset", "skip"}
SIZE_KEYS = {"limit", "pagesize", "page_size", "size", "perpage", "take"}
SAFE_REPLAY_HEADERS = {
    "accept",
    "content-type",
    "origin",
    "referer",
    "portal-channel",
    "portal-type",
    "website-path",
}
MAX_CAPTURE_BYTES = 5 * 1024 * 1024
JOB_KEY_HINTS = (
    "job",
    "position",
    "vacancy",
    "opening",
    "recruit",
    "require",
    "qualification",
    "responsib",
    "worklocation",
    "department",
)
ROLE_TITLE_PATTERN = re.compile(
    r"(工程师|研究员|开发|研发|测试|算法|产品经理|项目经理|设计师|"
    r"运营专员|管培生|培训生|实习生|顾问|分析师|专员|经理|总监|"
    r"engineer|developer|researcher|analyst|manager|designer|intern)",
    re.I,
)


def _first(row: dict[str, Any], keys: Iterable[str]) -> Any:
    return next((row.get(key) for key in keys if row.get(key) not in (None, "")), "")


def _text(value: Any) -> str:
    if isinstance(value, dict):
        return str(
            value.get("name")
            or value.get("cityName")
            or value.get("label")
            or value.get("value")
            or ""
        )
    if isinstance(value, list):
        return "、".join(part for item in value if (part := _text(item)))
    return str(value or "")


def _count(container: dict[str, Any], page_length: int) -> int:
    """Return only an explicit, plausible server total.

    A page length is not a total. Some recruitment APIs, including Moka's
    public browser endpoint, return ``total: 0`` even while more pages exist.
    Zero therefore means "unknown" here and must not stop pagination.
    """

    candidates: list[dict[str, Any]] = [container]
    for key in ("pagination", "page", "pager", "pageInfo", "jobStats"):
        nested = container.get(key)
        if isinstance(nested, dict):
            candidates.append(nested)
    for candidate in candidates:
        for key in COUNT_KEYS:
            value = candidate.get(key)
            try:
                number = int(value)
            except (TypeError, ValueError):
                continue
            if number > 0 and number >= page_length:
                return number
    return 0


def _canonical_job(row: dict[str, Any]) -> dict[str, Any] | None:
    title = _text(_first(row, TITLE_KEYS)).strip()
    if not title:
        return None
    job_id = _text(_first(row, ID_KEYS)).strip()
    location = _first(
        row,
        ("location", "locations", "workPlace", "workLocation", "city", "cityName"),
    )
    detail_url = _first(row, ("url", "applyUrl", "detailUrl", "jobUrl"))
    project_name = _text(
        _first(
            row,
            ("projectName", "projectFolder", "jobProject", "recruitmentProject"),
        )
    ).strip()
    recruit_type = _text(
        _first(
            row,
            (
                "recruit_type",
                "recruitType",
                "employmentType",
                "projectType",
                "type",
            ),
        )
    ).strip()
    if not recruit_type and any(
        marker in project_name.lower()
        for marker in ("校招", "校园招聘", "graduate", "campus")
    ):
        recruit_type = "校园招聘"
    if not job_id:
        identity = "\n".join(
            (title, _text(location), _text(detail_url), _text(row.get("department")))
        )
        job_id = "derived-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20]
    result = dict(row)
    result.update(
        {
            "id": job_id,
            "title": title,
            "description": _text(_first(row, DESCRIPTION_KEYS)),
            "requirement": _text(_first(row, REQUIREMENT_KEYS)),
            "location": _text(location),
            "dept": _text(
                _first(
                    row,
                    (
                        "dept",
                        "department",
                        "team",
                        "postType",
                        "jobCategory",
                        "zhineng",
                    ),
                )
            ),
            "date": _text(
                _first(row, ("date", "publishDate", "publishedAt", "updateDate"))
            ),
            "recruit_type": recruit_type,
            "projectName": project_name,
            "url": _text(detail_url),
        }
    )
    if job_id.startswith("derived-"):
        result["_id_source"] = "derived"
    return result


def _looks_like_job_row(
    row: dict[str, Any],
    job: dict[str, Any],
) -> bool:
    """过滤 CMS 宣传卡片、筛选项等“长得像岗位”的普通内容。"""

    decoded_title = html.unescape(html.unescape(str(job.get("title") or "")))
    if re.search(r"<[a-z][^>]*>", decoded_title, re.I):
        return False
    lowered_keys = " ".join(str(key).lower() for key in row)
    if any(hint in lowered_keys for hint in JOB_KEY_HINTS):
        return True
    if job.get("requirement"):
        return True
    detail_url = str(job.get("url") or "")
    if re.search(
        r"/(?:jobs?|positions?|vacanc(?:y|ies))/[^/?#]+",
        detail_url,
        re.I,
    ):
        return True
    return bool(
        job.get("description")
        and ROLE_TITLE_PATTERN.search(str(job.get("title") or ""))
    )


def extract_job_page(payload: Any) -> tuple[list[dict[str, Any]], int]:
    """从任意 JSON 树中选择最像岗位列表的数组。"""

    if isinstance(payload, dict) and {
        "data",
        "necromancer",
    }.issubset(payload):
        try:
            from parsers.moka import _decrypt

            payload = _decrypt(payload)
        except (ImportError, RuntimeError, TypeError, ValueError):
            pass

    candidates: list[tuple[tuple[int, int, int], list[dict[str, Any]], int]] = []

    def walk(value: Any, parent: dict[str, Any] | None, depth: int) -> None:
        if depth > 9:
            return
        if isinstance(value, dict):
            for child in value.values():
                walk(child, value, depth + 1)
            return
        if not isinstance(value, list) or not value:
            return
        rows = [row for row in value if isinstance(row, dict)]
        if not rows:
            return
        jobs = [
            job
            for row in rows
            if (job := _canonical_job(row)) and _looks_like_job_row(row, job)
        ]
        rich = sum(
            bool(job.get("description") or job.get("requirement")) for job in jobs
        )
        stable = sum(job.get("_id_source") != "derived" for job in jobs)
        if jobs and (stable or rich):
            container = parent or {}
            candidates.append(
                ((rich, stable, len(jobs)), jobs, _count(container, len(jobs)))
            )
        for row in rows:
            walk(row, row, depth + 1)

    walk(payload, payload if isinstance(payload, dict) else None, 0)
    if not candidates:
        return [], 0
    _, jobs, count = max(candidates, key=lambda item: item[0])
    return deduplicate_by_id(jobs), count


def _write_page(
    raw_pages_dir: Path,
    page: int,
    jobs: list[dict[str, Any]],
    count: int,
    spec: SourceSpec,
) -> None:
    raw_pages_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "_crawler": {
            "kind": spec.kind,
            "host": spec.host,
            "page": page,
            "page_size": len(jobs) or 1,
            "count_reliable": count > 0,
            "mode": "generic-browser",
        },
        "response": {"count": count, "jobs": jobs},
    }
    target = raw_pages_dir / f"page_{page:04d}.json"
    temporary = target.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    temporary.replace(target)


def resume_page_url(url: str, page_number: int) -> str | None:
    """仅修改输入 URL 已有的页码参数，避免凭空猜测站点路由。"""

    parts = urlsplit(url)
    pairs = parse_qsl(parts.query, keep_blank_values=True)
    changed = False
    updated: list[tuple[str, str]] = []
    for key, value in pairs:
        if not changed and key.lower() in PAGE_KEYS:
            updated.append((key, str(page_number)))
            changed = True
        else:
            updated.append((key, value))
    if not changed:
        return None
    return urlunsplit(
        (parts.scheme, parts.netloc, parts.path, urlencode(updated), parts.fragment)
    )


def _load_generic_resume(
    raw_pages_dir: Path,
    spec: SourceSpec,
) -> tuple[
    dict[str, dict[str, Any]],
    dict[str, int],
    list[str] | None,
    int | None,
    int,
]:
    unique: dict[str, dict[str, Any]] = {}
    source_pages: dict[str, int] = {}
    previous_ids: list[str] | None = None
    server_count: int | None = None
    page_count = 0
    for expected, path in enumerate(
        sorted(raw_pages_dir.glob("page_*.json")),
        start=1,
    ):
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            meta = payload.get("_crawler") or {}
            page_number = int(meta.get("page"))
            jobs = (payload.get("response") or {}).get("jobs") or []
            count = int((payload.get("response") or {}).get("count") or 0)
        except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise GenericBrowserError(f"通用断点损坏：{path.name}") from exc
        if (
            page_number != expected
            or meta.get("kind") != spec.kind
            or meta.get("host") != spec.host
            or not isinstance(jobs, list)
            or not jobs
        ):
            break
        previous_ids = [str(job.get("id") or "") for job in jobs]
        for job in jobs:
            job_id = str(job.get("id") or "")
            if job_id and job_id not in unique:
                unique[job_id] = job
                source_pages[job_id] = page_number
        page_count = page_number
        count_reliable = meta.get("count_reliable")
        if count_reliable is None:
            # Legacy pages did not record count provenance. A count equal to
            # one page may be the old page-length fallback, so only trust a
            # larger value.
            count_reliable = count > len(jobs)
        if count_reliable and count > 0:
            server_count = max(server_count or 0, count)
    return unique, source_pages, previous_ids, server_count, page_count


def _captcha_visible(page: Any) -> bool:
    try:
        body = page.locator("body").inner_text(timeout=2_000).lower()
    except Exception:
        return False
    return any(
        marker in body
        for marker in ("验证码", "安全验证", "完成验证", "拖动滑块", "captcha")
    )


def _pause_for_captcha(page: Any, logger: logging.Logger) -> None:
    if not _captcha_visible(page):
        return
    logger.warning("浏览器检测到验证码，请在浏览器窗口中手动完成")
    if not sys.stdin.isatty():
        raise GenericBrowserError("检测到验证码，但当前终端不可交互")
    input("完成验证码后按 Enter 继续；程序不会读取或导出 Cookie：")


def _initial_payloads(page: Any) -> list[Any]:
    script = """
    () => {
      const values = [];
      for (const key of ["__INITIAL_DATA__", "__NEXT_DATA__", "__NUXT__", "__APOLLO_STATE__"]) {
        if (window[key]) values.push(window[key]);
      }
      for (const node of document.querySelectorAll(
        'script[type="application/ld+json"],script#__NEXT_DATA__'
      )) {
        try { values.push(JSON.parse(node.textContent || "")); } catch (_) {}
      }
      return values;
    }
    """
    try:
        values = page.evaluate(script)
    except Exception:
        return []
    return values if isinstance(values, list) else []


def _best_page(payloads: Iterable[Any]) -> tuple[list[dict[str, Any]], int]:
    pages = [extract_job_page(payload) for payload in payloads]
    pages = [item for item in pages if item[0]]
    return max(pages, key=lambda item: (len(item[0]), item[1])) if pages else ([], 0)


def _best_observation(
    captures: Iterable[CapturedJSON],
    initial_payloads: Iterable[Any],
    dom_jobs: Iterable[dict[str, Any]] = (),
) -> PageObservation:
    candidates: list[tuple[int, PageObservation]] = []
    for capture in captures:
        jobs, count = extract_job_page(capture.payload)
        if jobs:
            candidates.append((3, PageObservation(jobs, count, capture)))
    for payload in initial_payloads:
        jobs, count = extract_job_page(payload)
        if jobs:
            candidates.append((2, PageObservation(jobs, count, None)))
    visible_jobs = deduplicate_by_id(list(dom_jobs))
    if visible_jobs:
        # DOM 通常没有可靠服务端总数，让后续分页控件决定何时停止。
        candidates.append((1, PageObservation(visible_jobs, 0, None)))
    if not candidates:
        return PageObservation([], 0, None)
    return max(
        candidates,
        key=lambda item: (
            item[0],
            len(item[1].jobs),
            item[1].count,
        ),
    )[1]


def is_job_detail_url(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    path = parts.path.lower()
    if re.search(
        r"/(?:jobs?|positions?|vacanc(?:y|ies))/"
        r"(?!list(?:/|$)|search(?:/|$)|apply(?:/|$)|index(?:/|$))"
        r"[^/?#]+",
        path,
    ):
        return True
    if re.search(r"/(?:job|position)[-_]?(?:detail|view)(?:/|$)", path):
        return True
    query_keys = {key.lower() for key, _ in parse_qsl(parts.query)}
    return bool(
        query_keys
        & {
            "jobid",
            "job_id",
            "positionid",
            "position_id",
            "jobadid",
            "postingid",
        }
    )


def _job_id_from_url(url: str, title: str) -> tuple[str, bool]:
    parts = urlsplit(url)
    for key, value in parse_qsl(parts.query):
        if key.lower() in {
            "jobid",
            "job_id",
            "positionid",
            "position_id",
            "jobadid",
            "postingid",
        } and value:
            return value, False
    segments = [segment for segment in parts.path.split("/") if segment]
    for marker in ("job", "jobs", "position", "positions", "vacancy", "vacancies"):
        if marker in [segment.lower() for segment in segments]:
            index = [segment.lower() for segment in segments].index(marker)
            if index + 1 < len(segments):
                return segments[index + 1], False
    identity = f"{parts.scheme}://{parts.netloc}{parts.path}\n{title}"
    return (
        "derived-" + hashlib.sha256(identity.encode("utf-8")).hexdigest()[:20],
        True,
    )


def _dom_job_cards(page: Any) -> list[dict[str, Any]]:
    script = """
    () => {
      const rows = [];
      const seen = new Set();
      for (const anchor of document.querySelectorAll("a[href]")) {
        const rect = anchor.getBoundingClientRect();
        if (!rect.width || !rect.height) continue;
        let url;
        try { url = new URL(anchor.href, location.href).href; } catch (_) { continue; }
        const parsed = new URL(url);
        const path = parsed.pathname.toLowerCase();
        const keys = [...parsed.searchParams.keys()].map(x => x.toLowerCase());
        const detail =
          /\\/(jobs?|positions?|vacanc(?:y|ies))\\/(?!list(?:\\/|$)|search(?:\\/|$)|apply(?:\\/|$)|index(?:\\/|$))[^/?#]+/i.test(path) ||
          /\\/(job|position)[-_]?(detail|view)(?:\\/|$)/i.test(path) ||
          keys.some(k => ["jobid","job_id","positionid","position_id","jobadid","postingid"].includes(k));
        if (!detail || seen.has(url)) continue;
        const container =
          anchor.closest("article,li,[class*='job'],[class*='position'],[class*='vacancy']") ||
          anchor;
        const heading = container.querySelector(
          "h1,h2,h3,h4,h5,[class*='title'],[class*='name']"
        );
        const rawTitle = (heading?.innerText || anchor.innerText || "").trim();
        const title = rawTitle.split(/\\r?\\n/).map(x => x.trim()).find(Boolean) || "";
        const text = (container.innerText || anchor.innerText || "").trim();
        if (title.length < 2 || title.length > 180 || text.length < 2) continue;
        seen.add(url);
        rows.push({ title, text: text.slice(0, 12000), url });
      }
      return rows;
    }
    """
    try:
        rows = page.evaluate(script)
    except Exception:
        return []
    jobs: list[dict[str, Any]] = []
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        title = re.sub(r"[ \t]+", " ", str(row.get("title") or "")).strip()
        url = str(row.get("url") or "")
        if not title or not is_job_detail_url(url):
            continue
        job_id, derived = _job_id_from_url(url, title)
        job = {
            "id": job_id,
            "title": title,
            "description": str(row.get("text") or ""),
            "requirement": "",
            "url": sanitize_url(url),
        }
        if derived:
            job["_id_source"] = "derived"
        jobs.append(job)
    return deduplicate_by_id(jobs)


def _scroll_for_more(
    page: Any,
    previous_ids: list[str],
    responses: list[CapturedJSON],
) -> bool:
    try:
        page.evaluate("window.scrollTo(0, document.documentElement.scrollHeight)")
        page.wait_for_timeout(1_500)
        observed = _best_observation(
            responses,
            _initial_payloads(page),
            _dom_job_cards(page),
        )
    except Exception:
        return False
    observed_ids = [str(job.get("id") or "") for job in observed.jobs]
    return bool(observed_ids and observed_ids != previous_ids)


def _open_job_entry(page: Any, logger: logging.Logger) -> bool:
    """主页没有岗位时，只点击明确的公开职位入口。"""

    labels = (
        "查看全部岗位",
        "全部岗位",
        "查看全部职位",
        "查看职位",
        "职位列表",
        "校招职位",
        "招聘职位",
        "开放职位",
        "搜索职位",
        "职位搜索",
        "view all jobs",
        "view jobs",
        "open positions",
    )
    controls = page.locator("button,a,[role='button']")
    for label in labels:
        candidates = controls.filter(has_text=re.compile(rf"^\s*{re.escape(label)}\s*$", re.I))
        for index in range(min(candidates.count(), 3)):
            candidate = candidates.nth(index)
            try:
                if not candidate.is_visible() or not candidate.is_enabled():
                    continue
                candidate.click()
                page.wait_for_timeout(1_500)
                logger.info("通用兜底已进入网页的“%s”入口", label)
                return True
            except Exception:
                continue
    return False


def infer_company_name(page_title: str, fallback: str) -> str:
    title = html.unescape(page_title or "").strip()
    candidates = [
        part.strip()
        for part in re.split(r"\s*[-|｜·—]\s*", title)
        if part.strip()
    ]
    generic = {"职位", "岗位", "招聘", "校园招聘", "社会招聘", "人才招聘"}
    for candidate in candidates:
        cleaned = re.sub(
            r"(?:20\d{2}届?)?(?:校园|社会|人才|应届生)?招聘(?:官网|网站|平台)?(?:.*)?$",
            "",
            candidate,
            flags=re.I,
        ).strip()
        if 1 < len(cleaned) <= 40 and cleaned.lower() not in generic:
            return cleaned
    return fallback


def _numeric(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _same_type_number(original: Any, value: int) -> Any:
    return str(value) if isinstance(original, str) else value


def _find_page_size(value: Any, fallback: int) -> int:
    if isinstance(value, dict):
        for key, item in value.items():
            number = _numeric(item)
            if key.lower() in SIZE_KEYS and number and number > 0:
                return number
        for item in value.values():
            found = _find_page_size(item, 0)
            if found:
                return found
    elif isinstance(value, list):
        for item in value:
            found = _find_page_size(item, 0)
            if found:
                return found
    return fallback


def captured_page_size(capture: CapturedJSON | None) -> int | None:
    """Read an explicit limit/page-size from a captured request."""

    if capture is None:
        return None
    found = 0
    if capture.post_data:
        stripped = capture.post_data.lstrip()
        content_type = capture.headers.get("content-type", "").lower()
        if "json" in content_type or stripped.startswith(("{", "[")):
            try:
                body_value = json.loads(capture.post_data)
            except json.JSONDecodeError:
                body_value = None
            if body_value is not None:
                found = _find_page_size(body_value, 0)
        else:
            form = dict(parse_qsl(capture.post_data, keep_blank_values=True))
            found = _find_page_size(form, 0)
    if not found:
        query = dict(parse_qsl(urlsplit(capture.url).query, keep_blank_values=True))
        found = _find_page_size(query, 0)
    return found or None


def inferred_terminal_count(
    *,
    server_count: int | None,
    capture: CapturedJSON | None,
    page_length: int,
    unique_count: int,
) -> int | None:
    """Infer completion from a short page only when no total is available."""

    if server_count is not None or page_length <= 0:
        return None
    requested_size = captured_page_size(capture)
    if requested_size is not None and page_length < requested_size:
        return unique_count
    return None


def _advance_mapping(value: Any, page_size: int) -> bool:
    """原地递增 JSON/form 中的分页字段，只修改明确的分页键。"""

    if isinstance(value, dict):
        offset_changed = False
        for key, item in value.items():
            number = _numeric(item)
            if key.lower() in OFFSET_KEYS and number is not None:
                value[key] = _same_type_number(item, number + page_size)
                offset_changed = True
        if offset_changed:
            return True
        page_changed = False
        for key, item in value.items():
            number = _numeric(item)
            if key.lower() in PAGE_KEYS and number is not None:
                value[key] = _same_type_number(item, number + 1)
                page_changed = True
        if page_changed:
            return True
        for item in value.values():
            if _advance_mapping(item, page_size):
                return True
    elif isinstance(value, list):
        for item in value:
            if _advance_mapping(item, page_size):
                return True
    return False


def advance_captured_request(
    capture: CapturedJSON,
    *,
    observed_page_size: int,
) -> tuple[str, str | None] | None:
    """生成下一页请求；敏感参数保持原样且仅存在内存。"""

    page_size = max(1, observed_page_size)
    next_body = capture.post_data
    body_changed = False
    if capture.post_data:
        stripped = capture.post_data.lstrip()
        content_type = capture.headers.get("content-type", "").lower()
        if "json" in content_type or stripped.startswith(("{", "[")):
            try:
                body_value = json.loads(capture.post_data)
            except json.JSONDecodeError:
                body_value = None
            if body_value is not None:
                body_value = deepcopy(body_value)
                page_size = _find_page_size(body_value, page_size)
                body_changed = _advance_mapping(body_value, page_size)
                if body_changed:
                    next_body = json.dumps(
                        body_value,
                        ensure_ascii=False,
                        separators=(",", ":"),
                    )
        else:
            pairs = parse_qsl(capture.post_data, keep_blank_values=True)
            form = {key: value for key, value in pairs}
            page_size = _find_page_size(form, page_size)
            body_changed = _advance_mapping(form, page_size)
            if body_changed:
                next_body = urlencode(form)

    parts = urlsplit(capture.url)
    query_pairs = parse_qsl(parts.query, keep_blank_values=True)
    query = {key: value for key, value in query_pairs}
    page_size = _find_page_size(query, page_size)
    query_changed = _advance_mapping(query, page_size)
    next_url = capture.url
    if query_changed:
        next_url = urlunsplit(
            (
                parts.scheme,
                parts.netloc,
                parts.path,
                urlencode(query),
                parts.fragment,
            )
        )
    if not body_changed and not query_changed:
        return None
    return next_url, next_body


def _replay_next_page(
    context: Any,
    capture: CapturedJSON,
    *,
    observed_page_size: int,
    logger: logging.Logger,
) -> PageObservation | None:
    advanced = advance_captured_request(
        capture,
        observed_page_size=observed_page_size,
    )
    if advanced is None:
        return None
    next_url, next_body = advanced
    last_error = ""
    for attempt in range(3):
        try:
            options: dict[str, Any] = {
                "method": capture.method,
                "headers": capture.headers,
                "timeout": 30_000,
                "fail_on_status_code": False,
            }
            if capture.method.upper() not in {"GET", "HEAD"} and next_body is not None:
                options["data"] = next_body
            response = context.request.fetch(next_url, **options)
            if response.status != 200:
                last_error = f"HTTP {response.status}"
                if response.status in {401, 403, 405}:
                    break
                raise GenericBrowserError(last_error)
            payload = response.json()
            next_capture = CapturedJSON(
                payload=payload,
                method=capture.method,
                headers=capture.headers,
                url=next_url,
                post_data=next_body,
            )
            jobs, count = extract_job_page(payload)
            if not jobs:
                raise GenericBrowserError("下一页 JSON 中没有识别到岗位")
            return PageObservation(jobs, count, next_capture)
        except Exception as exc:
            last_error = sanitize_text(str(exc))
            if attempt < 2:
                time.sleep(float(2**attempt))
    logger.info(
        "通用 JSON 内存分页不可用，改用网页翻页：%s",
        last_error or "未知原因",
    )
    return None


def _click_next(page: Any, next_number: int) -> bool:
    numbered = page.get_by_role("button", name=str(next_number), exact=True)
    if numbered.count() == 1 and numbered.is_enabled():
        numbered.click()
        return True
    numbered_items = page.locator(
        f"li[title='{next_number}']:not([class*='disabled']),"
        f"[class*='pagination-item-{next_number}']:not([class*='disabled'])"
    )
    if numbered_items.count():
        numbered_items.first.click()
        return True
    selectors = (
        "a[rel='next']",
        "button[aria-label*='next' i]",
        "button[title*='下一']",
        "a[aria-label*='next' i]",
        "li[title='下一页']:not([class*='disabled'])",
        "[class*='pagination-next']:not([class*='disabled'])",
    )
    for selector in selectors:
        locator = page.locator(selector)
        if locator.count() == 1 and locator.is_enabled():
            locator.click()
            return True
    for label in ("下一页", "Next", "next"):
        locator = page.get_by_role("button", name=label, exact=True)
        if locator.count() == 1 and locator.is_enabled():
            locator.click()
            return True
    moves = page.locator(
        ".brick-pagination-page-number-move:not([disabled]),"
        ".pagination-next:not([disabled]),.ant-pagination-next:not(.ant-pagination-disabled)"
    )
    count = moves.count()
    if count:
        moves.nth(count - 1).click()
        return True
    return False


def is_public_json_candidate(
    *,
    status: int,
    resource_type: str,
    content_length: str | None,
) -> bool:
    """只尝试解析成功且体积受控的公开异步请求。

    某些招聘站把 JSON 响应标成 text/plain，不能只依赖
    Content-Type；同时排除文档、脚本和图片，避免读取无关资源。
    """

    if status != 200 or resource_type.lower() not in {"xhr", "fetch"}:
        return False
    if not content_length:
        return True
    try:
        return 0 <= int(content_length) <= MAX_CAPTURE_BYTES
    except ValueError:
        return True


def crawl_with_generic_browser(
    spec: SourceSpec,
    raw_pages_dir: Path,
    *,
    profile_dir: Path,
    headless: bool = False,
    logger: logging.Logger | None = None,
    max_pages: int = 100,
) -> CrawlResult:
    logger = logger or logging.getLogger("job_finder")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError as exc:
        raise GenericBrowserError(
            "未安装 Playwright，请先运行 pip install -r requirements.txt"
        ) from exc

    result = CrawlResult(mode="generic-browser")
    unique: dict[str, dict[str, Any]] = {}
    previous_ids: list[str] | None = None
    profile_dir.mkdir(parents=True, exist_ok=True)
    playwright = sync_playwright().start()
    context = None
    responses: list[CapturedJSON] = []
    try:
        (
            saved_unique,
            saved_source_pages,
            saved_previous_ids,
            saved_server_count,
            saved_pages,
        ) = _load_generic_resume(raw_pages_dir, spec)
        start_url = spec.input_url
        start_page = 1
        if saved_pages:
            resumed_url = resume_page_url(spec.input_url, saved_pages + 1)
            if resumed_url is not None:
                unique.update(saved_unique)
                result.source_pages.update(saved_source_pages)
                previous_ids = saved_previous_ids
                result.server_count = saved_server_count
                result.resumed_pages = saved_pages
                start_page = saved_pages + 1
                start_url = resumed_url
                logger.info(
                    "通用浏览器从第 %s 页断点继续，已恢复 %s 个岗位",
                    start_page,
                    len(unique),
                )
                if (
                    result.server_count is not None
                    and len(unique) >= result.server_count
                ):
                    result.raw_jobs = list(unique.values())
                    logger.info(
                        "通用断点已经完整：%s/%s，无需再次访问网页",
                        len(unique),
                        result.server_count,
                    )
                    return result.finalize()
            else:
                logger.info(
                    "已有 %s 页通用断点，但输入 URL 没有页码参数；"
                    "本次从第一页重新验证",
                    saved_pages,
                )
        options = {
            "user_data_dir": str(profile_dir),
            "headless": headless,
            "viewport": {"width": 1440, "height": 960},
        }
        try:
            context = playwright.chromium.launch_persistent_context(
                channel="msedge", **options
            )
            logger.info("通用网站兜底已使用本机 Microsoft Edge")
        except Exception:
            context = playwright.chromium.launch_persistent_context(**options)
            logger.info("通用网站兜底已使用 Playwright Chromium")
        page = context.pages[0] if context.pages else context.new_page()
        page.set_default_timeout(30_000)

        def capture(response: Any) -> None:
            try:
                request = response.request
                is_async = request.resource_type.lower() in {"xhr", "fetch"}
                if is_public_json_candidate(
                    status=response.status,
                    resource_type=request.resource_type,
                    content_length=response.headers.get("content-length"),
                ):
                    try:
                        payload = response.json()
                    except Exception:
                        logger.debug(
                            "通用兜底忽略非 JSON 异步响应：HTTP %s，类型 %s，%s",
                            response.status,
                            response.headers.get("content-type", ""),
                            sanitize_url(response.url),
                        )
                        return
                    safe_headers = {
                        key.lower(): value
                        for key, value in request.headers.items()
                        if key.lower() in SAFE_REPLAY_HEADERS
                    }
                    responses.append(
                        CapturedJSON(
                            payload=payload,
                            method=request.method.upper(),
                            headers=safe_headers,
                            url=request.url,
                            post_data=request.post_data,
                        )
                    )
                    logger.debug(
                        "通用兜底捕获 JSON：%s",
                        sanitize_url(response.url),
                    )
                elif is_async:
                    logger.debug(
                        "通用兜底忽略异步响应：HTTP %s，类型 %s，%s",
                        response.status,
                        response.headers.get("content-type", ""),
                        sanitize_url(response.url),
                    )
            except Exception:
                return

        context.on("response", capture)
        last_error = ""
        page_opened = False
        for attempt in range(3):
            try:
                logger.info("浏览器打开招聘页：%s", sanitize_url(start_url))
                page.goto(
                    start_url,
                    wait_until="commit",
                    timeout=30_000,
                )
                page_opened = True
                break
            except Exception as exc:
                last_error = sanitize_text(str(exc))
                _pause_for_captcha(page, logger)
                if "ERR_NETWORK_ACCESS_DENIED" in last_error:
                    break
                if attempt < 2:
                    time.sleep(2**attempt)
        if not page_opened:
            raise GenericBrowserError(_navigation_failure_message(last_error))

        pending_direct: PageObservation | None = None
        direct_replay_disabled = False
        for page_number in range(start_page, max_pages + 1):
            page_jobs: list[dict[str, Any]] = []
            count = 0
            page_capture: CapturedJSON | None = None
            last_observed_ids: list[str] = []
            if pending_direct is not None:
                page_jobs = pending_direct.jobs
                count = pending_direct.count
                page_capture = pending_direct.capture
                pending_direct = None
            else:
                for page_attempt in range(3):
                    for _observation in range(4):
                        try:
                            page.wait_for_load_state("networkidle", timeout=8_000)
                        except Exception:
                            pass
                        page.wait_for_timeout(700)
                        observed = _best_observation(
                            responses,
                            _initial_payloads(page),
                            _dom_job_cards(page),
                        )
                        logger.debug(
                            "通用兜底观察第 %s 页：候选响应 %s，"
                            "识别岗位 %s，URL %s",
                            page_number,
                            len(responses),
                            len(observed.jobs),
                            sanitize_url(page.url),
                        )
                        responses.clear()
                        observed_ids = [str(job["id"]) for job in observed.jobs]
                        last_observed_ids = observed_ids
                        if observed.jobs and (
                            previous_ids is None or observed_ids != previous_ids
                        ):
                            page_jobs = observed.jobs
                            count = observed.count
                            page_capture = observed.capture
                            break
                    if page_jobs:
                        break
                    if page_attempt < 2:
                        if page_number == start_page == 1 and page_attempt == 0:
                            responses.clear()
                            if _open_job_entry(page, logger):
                                continue
                        delay = float(2**page_attempt)
                        logger.info(
                            "第 %s 页暂未识别到岗位，%s 秒后重新加载"
                            "（第 %s/3 次）",
                            page_number,
                            int(delay),
                            page_attempt + 2,
                        )
                        time.sleep(delay)
                        responses.clear()
                        try:
                            page.reload(wait_until="commit", timeout=30_000)
                        except Exception as exc:
                            logger.debug(
                                "第 %s 页重新加载失败：%s",
                                page_number,
                                sanitize_text(str(exc)),
                            )
            if not page_jobs:
                _pause_for_captcha(page, logger)
                result.failed_pages.append(page_number)
                if previous_ids is not None and last_observed_ids == previous_ids:
                    result.errors.append(
                        f"第 {page_number - 1}、{page_number} 页岗位 ID 完全相同，已停止"
                    )
                else:
                    result.errors.append(
                        f"第 {page_number} 页未从公开 JSON 响应或页面数据中识别到岗位"
                    )
                break
            if not result.detected_company:
                try:
                    result.detected_company = infer_company_name(
                        page.title(),
                        spec.company,
                    )
                except Exception:
                    result.detected_company = spec.company
            page_ids = [str(job["id"]) for job in page_jobs]
            previous_ids = page_ids
            if count > 0:
                result.server_count = max(result.server_count or 0, count)
            result.requested_pages += 1
            _write_page(raw_pages_dir, page_number, page_jobs, count, spec)
            for job in page_jobs:
                job_id = str(job["id"])
                if job_id not in unique:
                    unique[job_id] = job
                    result.source_pages[job_id] = page_number
            logger.info(
                "%s 通用兜底第 %s 页：返回 %s，累计去重 %s/%s",
                spec.company,
                page_number,
                len(page_jobs),
                len(unique),
                result.server_count if result.server_count is not None else "未知",
            )
            if result.server_count and len(unique) >= result.server_count:
                break
            terminal_count = inferred_terminal_count(
                server_count=result.server_count,
                capture=page_capture,
                page_length=len(page_jobs),
                unique_count=len(unique),
            )
            if terminal_count is not None:
                result.server_count = terminal_count
                logger.info(
                    "%s 通用兜底检测到短页，按实际去重数量完成：%s",
                    spec.company,
                    terminal_count,
                )
                break
            if page_capture is not None and not direct_replay_disabled:
                replayed = _replay_next_page(
                    context,
                    page_capture,
                    observed_page_size=len(page_jobs),
                    logger=logger,
                )
                if replayed is not None:
                    replayed_ids = [str(job["id"]) for job in replayed.jobs]
                    if replayed_ids == page_ids:
                        result.failed_pages.append(page_number + 1)
                        result.errors.append(
                            f"第 {page_number}、{page_number + 1} 页岗位 ID 完全相同，已停止"
                        )
                        break
                    pending_direct = replayed
                    time.sleep(random.uniform(0.5, 1.5))
                    continue
                direct_replay_disabled = True
            if not _click_next(page, page_number + 1):
                if _scroll_for_more(page, page_ids, responses):
                    logger.debug("通用兜底滚动页面后发现新的岗位批次")
                    continue
                if result.server_count and len(unique) < result.server_count:
                    result.failed_pages.append(page_number + 1)
                    result.errors.append("页面没有可用的下一页控件，采集未达到服务端数量")
                else:
                    result.server_count = len(unique)
                break
            page.wait_for_timeout(500)
            logger.debug(
                "通用兜底翻页后页面：%s",
                [sanitize_url(candidate.url) for candidate in context.pages],
            )
            if page.url == "about:blank":
                live_pages = [
                    candidate
                    for candidate in context.pages
                    if candidate.url and candidate.url != "about:blank"
                ]
                if live_pages:
                    page = live_pages[-1]
                    page.set_default_timeout(30_000)
        result.raw_jobs = list(unique.values())
        if any(job.get("_id_source") == "derived" for job in result.raw_jobs):
            result.warnings.append(
                "部分岗位未提供公开 ID，通用兜底使用稳定内容摘要作为替代 ID"
            )
        return result.finalize()
    finally:
        if context is not None:
            context.close()
        playwright.stop()
