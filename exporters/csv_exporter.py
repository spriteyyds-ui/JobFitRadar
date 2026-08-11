from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Iterable

COLUMNS = [
    ("rank", "排名"),
    ("title", "岗位名称"),
    ("cities", "城市"),
    ("job_function", "职能分类"),
    ("total_score", "总分"),
    ("recommendation", "推荐等级"),
    ("direction_score", "方向匹配"),
    ("skill_score", "技术能力匹配"),
    ("experience_score", "实际经历匹配"),
    ("education_score", "学历专业匹配"),
    ("career_value_score", "职业发展价值"),
    ("hard_requirement_score", "硬性门槛"),
    ("matched_points", "匹配优势"),
    ("gaps", "主要短板"),
    ("hard_risks", "硬性风险"),
    ("id", "岗位ID"),
    ("source_url", "原始链接"),
]


def _display(value: Any) -> Any:
    if isinstance(value, list):
        return "；".join(str(item) for item in value)
    return value


def write_ranked_csv(path: Path, jobs: Iterable[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=[label for _, label in COLUMNS])
        writer.writeheader()
        for job in jobs:
            writer.writerow(
                {label: _display(job.get(key, "")) for key, label in COLUMNS}
            )
