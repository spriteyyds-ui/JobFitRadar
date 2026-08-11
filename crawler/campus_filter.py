"""在全量岗位中筛选目标毕业年份的校园招聘岗位。"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable


@dataclass(frozen=True)
class CampusFilterResult:
    jobs: list[dict[str, Any]]
    excluded_count: int
    uncertain_count: int
    internship_excluded_count: int
    year_conflict_count: int


def _flatten(value: Any) -> str:
    if isinstance(value, dict):
        return " ".join(_flatten(item) for item in value.values())
    if isinstance(value, list):
        return " ".join(_flatten(item) for item in value)
    return str(value or "")


def _job_text(job: dict[str, Any]) -> str:
    keys = (
        "title",
        "name",
        "adJobName",
        "positionName",
        "description",
        "requirement",
        "jobDescription",
        "jobRequirement",
        "jobDuty",
        "projectName",
        "subject_name",
        "recruit_type",
        "recruitmentTypeName",
        "recruitTypeName",
        "graduationYear",
        "type",
        "jd",
        "_source_scope",
    )
    return " ".join(_flatten(job.get(key)) for key in keys).lower()


def _recruitment_scope_text(job: dict[str, Any]) -> str:
    """只看岗位名称和招聘类型，避免把“有实习经验优先”误判为实习岗。"""

    keys = (
        "title",
        "name",
        "adJobName",
        "positionName",
        "projectName",
        "subject_name",
        "job_subject",
        "recruit_type",
        "recruitmentTypeName",
        "recruitTypeName",
        "employmentType",
        "type",
        "_source_scope",
    )
    return " ".join(_flatten(job.get(key)) for key in keys).lower()


def _is_internship(job: dict[str, Any]) -> bool:
    scope = _recruitment_scope_text(job)
    return "实习" in scope or bool(
        re.search(r"\bintern(?:ship)?\b", scope, re.I)
    )


def _explicit_years(text: str) -> set[int]:
    years: set[int] = set()
    for value in re.findall(
        r"(?<![0-9A-Za-z])(20\d{2}|\d{2})(?!\d)\s*(?:届|校招)|"
        r"class\s+of\s+(20\d{2})",
        text,
        re.I,
    ):
        raw = next((part for part in value if part), "")
        if not raw:
            continue
        number = int(raw)
        years.add(number if number >= 2000 else 2000 + number)
    # Named campus projects often place a plan name between the year and the
    # recruitment marker, for example ``2027 “拓疆者”校园招聘``.
    for raw in re.findall(
        r"(?<![0-9A-Za-z])(20\d{2}|\d{2})(?!\d)(?=.{0,24}"
        r"(?:校园招聘|校招|提前批|人才计划|招聘计划))",
        text,
        re.I,
    ):
        number = int(raw)
        years.add(number if number >= 2000 else 2000 + number)
    return years


def _structured_graduation_years(job: dict[str, Any]) -> set[int]:
    raw = job.get("graduationYear")
    if isinstance(raw, list):
        values = raw
    else:
        values = [raw]
    years: set[int] = set()
    for value in values:
        match = re.search(r"(?<!\d)(20\d{2})(?!\d)", _flatten(value))
        if match:
            years.add(int(match.group(1)))
    return years


def filter_campus_year(
    jobs: Iterable[dict[str, Any]],
    year: int = 2027,
) -> CampusFilterResult:
    short = str(year)[-2:]
    year_patterns = (
        rf"(?<!\d){year}\s*届",
        rf"(?<!\d){short}\s*届",
        rf"(?<!\d){year}\s*校招",
        rf"(?<!\d){short}\s*校招",
        rf"class\s+of\s+{year}",
        rf"graduat(?:e|ion)\s*(?:year)?\s*[:：]?\s*{year}",
    )
    campus_markers = (
        "校招",
        "校园招聘",
        "应届",
        "毕业生",
        "博士生招聘",
        "graduate",
        "campus",
        "new grad",
    )
    jobs_list = list(jobs)
    selected: list[dict[str, Any]] = []
    uncertain = 0
    internship_excluded = 0
    year_conflicts = 0
    for job in jobs_list:
        if _is_internship(job):
            internship_excluded += 1
            continue
        # ATS 已明确标注为社招渠道时，以结构化渠道为准。岗位正文可能
        # 提到“负责校园招聘”或“服务应届生”，不能因此把招聘专员等
        # 社招岗位混入校招结果。
        source_scope = _flatten(job.get("_source_scope")).strip().lower()
        if source_scope in {"social", "社会招聘", "社会", "社招"}:
            continue
        text = _job_text(job)
        scope_years = _explicit_years(_recruitment_scope_text(job))
        structured_years = _structured_graduation_years(job)
        year_match = year in scope_years or any(
            re.search(pattern, text, re.I) for pattern in year_patterns
        )
        # 标题、招聘项目或结构化字段明确标注其他届次时，岗位正文里偶然
        # 出现普通年份不能覆盖该强信号；但正文明确写了目标届次时保留，
        # 交给用户人工复核。
        wrong_year_scope = (scope_years and year not in scope_years) or (
            structured_years and year not in structured_years
        )
        if wrong_year_scope and not year_match:
            continue
        campus_match = any(marker in text for marker in campus_markers)
        qualifies = False
        is_uncertain = False
        if year_match and campus_match:
            qualifies = True
        # 招聘站返回结构化 graduationYear 时，年份本身就是强校园信号。
        elif year in structured_years:
            qualifies = True
        # 明确 2027 项目名称有时不再重复“校招”二字。
        elif year_match and any(
            key in text for key in ("招聘", "实习", "博士", "提前批", "技术专场")
        ):
            qualifies = True
        elif campus_match and not re.search(
            r"20\d{2}\s*(?:届|校招)|(?<!\d)\d{2}\s*(?:届|校招)",
            text,
        ):
            qualifies = True
            is_uncertain = True

        if not qualifies:
            continue
        selected.append(job)
        if wrong_year_scope:
            year_conflicts += 1
        if is_uncertain:
            uncertain += 1
    return CampusFilterResult(
        jobs=selected,
        excluded_count=len(jobs_list) - len(selected),
        uncertain_count=uncertain,
        internship_excluded_count=internship_excluded,
        year_conflict_count=year_conflicts,
    )
