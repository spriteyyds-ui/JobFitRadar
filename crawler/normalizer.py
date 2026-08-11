"""将飞书岗位对象规范化为稳定结构。"""

from __future__ import annotations

import html
import re
from typing import Any, Iterable
from urllib.parse import urlencode

from .url_parser import PortalConfig

_BREAK_TAGS = re.compile(
    r"(?i)</?(?:br|p|div|li|ul|ol|section|article|h[1-6])(?:\s[^>]*)?>"
)
_ANY_TAG = re.compile(r"<[^>]+>")
_INLINE_SPACES = re.compile(r"[^\S\r\n]+")
_TOO_MANY_LINES = re.compile(r"\n{3,}")


def clean_job_text(value: Any) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n").replace("\r", "\n")
    text = _BREAK_TAGS.sub("\n", text)
    text = _ANY_TAG.sub("", text)
    text = html.unescape(text)
    lines = [_INLINE_SPACES.sub(" ", line).strip() for line in text.split("\n")]
    text = "\n".join(lines).strip()
    return _TOO_MANY_LINES.sub("\n\n", text)


def _named(value: Any) -> str:
    if isinstance(value, dict):
        return _named(
            value.get("name")
            or value.get("title")
            or value.get("i18n_name")
            or value.get("i18n")
            or value.get("zh_cn")
            or ""
        )
    return clean_job_text(value)


def _cities(post: dict[str, Any]) -> list[str]:
    result: list[str] = []
    for item in post.get("city_list") or []:
        name = _named(item)
        if name and name not in result:
            result.append(name)
    return result


def _subject(post: dict[str, Any], fallback_id: str) -> tuple[str, str]:
    subject = post.get("job_subject")
    if isinstance(subject, list):
        subject = subject[0] if subject else {}
    if isinstance(subject, dict):
        return (
            str(subject.get("id") or subject.get("subject_id") or fallback_id),
            _named(subject),
        )
    return fallback_id, ""


def _degree_code(post: dict[str, Any]) -> Any:
    info = post.get("job_post_info")
    degree = info.get("required_degree") if isinstance(info, dict) else None
    if isinstance(degree, dict):
        return degree.get("code", degree.get("id"))
    return degree


def _job_function(post: dict[str, Any]) -> tuple[str, str]:
    # 部分飞书租户把同一职能分类返回为 job_category。
    function = post.get("job_function") or post.get("job_category")
    if not isinstance(function, dict):
        return _named(function), ""
    parent = (
        function.get("parent_name")
        or function.get("parent_job_function")
        or function.get("parent")
        or ""
    )
    return _named(function), _named(parent)


def _source_url(config: PortalConfig, job_id: str) -> str:
    path = f"/{config.website_path}/position/{job_id}/detail"
    query_values: dict[str, str] = {}
    if config.project_id:
        query_values["project"] = config.project_id
    elif config.category_ids:
        query_values["category"] = ",".join(config.category_ids)
    query = urlencode(query_values)
    suffix = f"?{query}" if query else ""
    return f"https://{config.host}{path}{suffix}"


def normalize_job(
    post: dict[str, Any],
    config: PortalConfig,
    source_page: int | None,
) -> dict[str, Any]:
    job_id = str(post.get("id") or "")
    function, function_parent = _job_function(post)
    subject_id, subject_name = _subject(post, config.project_id)
    return {
        "id": job_id,
        "title": clean_job_text(post.get("title")),
        "description": clean_job_text(post.get("description")),
        "requirement": clean_job_text(post.get("requirement")),
        "cities": _cities(post),
        "job_function": function,
        "job_function_parent": function_parent,
        "recruit_type": _named(post.get("recruit_type")),
        "subject_id": subject_id,
        "subject_name": subject_name,
        "required_degree_code": _degree_code(post),
        "publish_time": post.get("publish_time"),
        "source_url": _source_url(config, job_id),
        "source_page": source_page,
    }


def normalize_jobs(
    posts: Iterable[dict[str, Any]],
    config: PortalConfig,
    source_pages: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    source_pages = source_pages or {}
    seen: set[str] = set()
    normalized: list[dict[str, Any]] = []
    for post in posts:
        job_id = str(post.get("id") or "")
        if not job_id or job_id in seen:
            continue
        seen.add(job_id)
        normalized.append(
            normalize_job(post, config, source_pages.get(job_id))
        )
    return normalized


def _split_cities(value: Any) -> list[str]:
    if isinstance(value, list):
        result: list[str] = []
        for item in value:
            name = _named(item)
            if name and name not in result:
                result.append(name)
        return result
    return [
        part.strip()
        for part in re.split(r"[,，、;/|]+", clean_job_text(value))
        if part.strip()
    ]


def normalize_external_job(
    post: dict[str, Any],
    *,
    kind: str,
    source_page: int | None,
    source_url: str,
) -> dict[str, Any]:
    job_id = str(
        post.get("id")
        or post.get("idProjPosition")
        or post.get("adId")
        or post.get("jobPostingId")
        or post.get("req_id")
        or ""
    )
    if kind == "oppo":
        cities = _split_cities(post.get("workCityName"))
        title = post.get("positionName")
        description = post.get("positionDesc")
        requirement = post.get("positionRequire")
        function = post.get("positionTypeName")
        recruit_type = post.get("recruitmentTypeName")
        subject_name = post.get("projectName")
        publish_time = post.get("releaseTime")
        degree = post.get("degreeName") or post.get("education")
        detail_url = source_url
    elif kind == "inovance":
        cities = _split_cities(post.get("workLocation"))
        title = post.get("adJobName")
        description = post.get("jobDescription")
        requirement = post.get("jobRequirement")
        function = post.get("segment")
        recruit_type = "校园招聘"
        subject_name = "2027届校园招聘"
        publish_time = post.get("publishTime")
        degree = post.get("degreeDesc") or post.get("degree")
        detail_url = (
            f"https://recruit.inovance.com/#/campus/jobs/{job_id}"
        )
    elif kind == "pdd":
        cities = _split_cities(post.get("workLocationName"))
        title = post.get("name")
        description = post.get("jobDuty")
        requirement = post.get("jobRequirement")
        function = post.get("jobName")
        recruit_type = post.get("recruitTypeName")
        subject_name = f"{post.get('graduationYear') or ''}届校园招聘"
        publish_time = post.get("releaseTime")
        degree = post.get("degree")
        detail_url = (
            "https://careers.pddglobalhr.com/campus/grad/detail?"
            + urlencode({"positionId": job_id})
        )
    else:
        cities = _split_cities(post.get("location") or post.get("locations"))
        title = post.get("title") or post.get("name")
        description = (
            post.get("description")
            or post.get("workContent")
            or post.get("jd")
            or post.get("content")
        )
        requirement = post.get("requirement") or post.get("serviceCondition")
        function = (
            post.get("dept")
            or post.get("postType")
            or post.get("department")
            or post.get("team")
        )
        recruit_type = (
            post.get("recruit_type")
            or post.get("recruitType")
            or post.get("type")
            or post.get("employment_type")
        )
        subject_name = (
            post.get("projectName")
            or post.get("subject_name")
            or post.get("projectType")
            or recruit_type
        )
        publish_time = post.get("date") or post.get("published_at")
        degree = post.get("required_degree")
        detail_url = post.get("url") or post.get("apply_url") or source_url
    return {
        "id": job_id,
        "title": clean_job_text(title),
        "description": clean_job_text(description),
        "requirement": clean_job_text(requirement),
        "cities": cities,
        "job_function": clean_job_text(function),
        "job_function_parent": "",
        "recruit_type": clean_job_text(recruit_type),
        "subject_id": "",
        "subject_name": clean_job_text(subject_name),
        "required_degree_code": degree,
        "publish_time": publish_time,
        "source_url": str(detail_url or source_url),
        "source_page": source_page,
    }


def normalize_external_jobs(
    posts: Iterable[dict[str, Any]],
    *,
    kind: str,
    source_pages: dict[str, int] | None,
    source_url: str,
) -> list[dict[str, Any]]:
    source_pages = source_pages or {}
    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for post in posts:
        job_id = str(
            post.get("id")
            or post.get("idProjPosition")
            or post.get("adId")
            or post.get("jobPostingId")
            or post.get("req_id")
            or ""
        )
        if not job_id or job_id in seen:
            continue
        seen.add(job_id)
        result.append(
            normalize_external_job(
                post,
                kind=kind,
                source_page=source_pages.get(job_id),
                source_url=source_url,
            )
        )
    return result
