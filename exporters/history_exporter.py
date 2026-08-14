"""保存可切换的历次公司分析报告。"""

from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .html_report import write_html_report
from .json_exporter import write_json
from time_utils import beijing_iso, beijing_stamp, format_beijing

SNAPSHOT_FILES = (
    "jobs_all_raw.json",
    "jobs_raw.json",
    "jobs_normalized.json",
    "jobs_ranked.csv",
    "jobs_ranked.xlsx",
)

ROOT_DATA_FILES = (
    "crawl_summary.json",
    "jobs_ranked.json",
    *SNAPSHOT_FILES,
)


def _source_value(summary: dict[str, Any], key: str) -> str:
    source = summary.get("source")
    if not isinstance(source, dict):
        return ""
    value = source.get(key)
    return str(value or "").strip()


def history_key(summary: dict[str, Any]) -> str:
    """使用来源与招聘范围生成稳定、无凭证的目录名。"""

    host = _source_value(summary, "host") or _source_value(summary, "kind") or "unknown"
    scope = (
        _source_value(summary, "project_id")
        or _source_value(summary, "site_id")
        or _source_value(summary, "site")
        or _source_value(summary, "website_path")
    )
    raw = f"{host}__{scope}" if scope else host
    safe = re.sub(r"[^0-9A-Za-z._-]+", "-", raw).strip("-.")
    return safe[:120] or "unknown"


def _report_title(
    jobs: list[dict[str, Any]],
    summary: dict[str, Any],
) -> str:
    company = _source_value(summary, "company")
    if company:
        return f"{company}校招岗位个人匹配报告"
    subject = next(
        (str(job.get("subject_name")) for job in jobs if job.get("subject_name")),
        "校招岗位",
    )
    return f"{subject}个人匹配报告"


def _history_label(
    jobs: list[dict[str, Any]],
    summary: dict[str, Any],
) -> str:
    company = _source_value(summary, "company") or _source_value(summary, "host")
    subject = next(
        (str(job.get("subject_name")) for job in jobs if job.get("subject_name")),
        "",
    )
    if subject and subject not in company:
        return f"{company} · {subject}"
    return company or "未知公司"


def _load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _snapshot_entries(history_dir: Path) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    if not history_dir.exists():
        return entries
    for directory in history_dir.iterdir():
        jobs_path = directory / "jobs_ranked.json"
        summary_path = directory / "crawl_summary.json"
        metadata_path = directory / "history_metadata.json"
        if not directory.is_dir() or not jobs_path.is_file() or not summary_path.is_file():
            continue
        try:
            jobs = _load_json(jobs_path)
            summary = _load_json(summary_path)
            metadata = _load_json(metadata_path) if metadata_path.is_file() else {}
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(jobs, list) or not isinstance(summary, dict):
            continue
        entries.append(
            {
                "key": directory.name,
                "label": str(metadata.get("label") or _history_label(jobs, summary)),
                "company": _source_value(summary, "company"),
                "updated_at": str(metadata.get("updated_at") or ""),
                "jobs": jobs,
                "summary": summary,
                "title": str(metadata.get("title") or _report_title(jobs, summary)),
            }
        )
    entries.sort(key=lambda item: (item["updated_at"], item["label"]), reverse=True)
    return entries


def _navigation(
    entries: list[dict[str, Any]],
    *,
    active_key: str,
    from_root: bool,
) -> list[dict[str, Any]]:
    return [
        {
            "key": entry["key"],
            "label": entry["label"],
            "job_count": len(entry["jobs"]),
            "updated_at": entry["updated_at"],
            "updated_at_display": format_beijing(entry["updated_at"]),
            "href": (
                f"history/{entry['key']}/report.html"
                if from_root
                else f"../{entry['key']}/report.html"
            ),
            "active": entry["key"] == active_key,
        }
        for entry in entries
    ]


def _write_history_views(
    output_dir: Path,
    entries: list[dict[str, Any]],
    *,
    active_key: str,
    template_path: Path,
) -> Path:
    history_dir = output_dir / "history"
    write_json(
        history_dir / "index.json",
        [
            {
                "key": entry["key"],
                "label": entry["label"],
                "company": entry["company"],
                "updated_at": entry["updated_at"],
                "job_count": len(entry["jobs"]),
            }
            for entry in entries
        ],
    )

    if not entries:
        root_report = output_dir / "report.html"
        write_html_report(
            root_report,
            [],
            {
                "mode": "history-empty",
                "server_count": 0,
                "actual_count": 0,
                "unique_count": 0,
                "missing_count": 0,
                "failed_pages": [],
                "complete": True,
                "campus_target_year": 2027,
                "campus_target_count": 0,
                "campus_internship_excluded_count": 0,
                "campus_year_uncertain_count": 0,
                "campus_year_conflict_count": 0,
                "source": {"company": ""},
            },
            template_path=template_path,
            project_name="暂无历史分析",
            history=[],
        )
        return root_report

    for entry in entries:
        write_html_report(
            history_dir / entry["key"] / "report.html",
            entry["jobs"],
            entry["summary"],
            template_path=template_path,
            project_name=entry["title"],
            history=_navigation(
                entries,
                active_key=entry["key"],
                from_root=False,
            ),
        )

    active = next(
        (entry for entry in entries if entry["key"] == active_key),
        entries[0],
    )
    root_report = output_dir / "report.html"
    write_html_report(
        root_report,
        active["jobs"],
        active["summary"],
        template_path=template_path,
        project_name=active["title"],
        history=_navigation(entries, active_key=active["key"], from_root=True),
    )
    return root_report


def _restore_snapshot_to_root(output_dir: Path, key: str) -> None:
    snapshot_dir = output_dir / "history" / key
    for filename in ROOT_DATA_FILES:
        source = snapshot_dir / filename
        target = output_dir / filename
        if source.is_file():
            shutil.copy2(source, target)
        elif target.is_file():
            target.unlink()


def ensure_history_report(
    output_dir: Path,
    *,
    template_path: Path,
) -> Path:
    """Build the current report from saved history, including the empty state."""

    entries = _snapshot_entries(output_dir / "history")
    active_key = ""
    summary_path = output_dir / "crawl_summary.json"
    if summary_path.is_file():
        try:
            summary = _load_json(summary_path)
            if isinstance(summary, dict):
                active_key = history_key(summary)
        except (OSError, json.JSONDecodeError):
            pass
    if entries and active_key not in {entry["key"] for entry in entries}:
        active_key = entries[0]["key"]
    return _write_history_views(
        output_dir,
        entries,
        active_key=active_key,
        template_path=template_path,
    )


def delete_history_snapshot(
    output_dir: Path,
    key: str,
    *,
    template_path: Path,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Remove one history entry from the UI and keep a recoverable archive."""

    if not re.fullmatch(r"[0-9A-Za-z._-]{1,120}", key):
        raise ValueError("历史记录编号无效")

    history_dir = output_dir / "history"
    entries = _snapshot_entries(history_dir)
    active_key = ""
    root_summary = output_dir / "crawl_summary.json"
    if root_summary.is_file():
        try:
            value = _load_json(root_summary)
            if isinstance(value, dict):
                active_key = history_key(value)
        except (OSError, json.JSONDecodeError):
            pass

    target = next((entry for entry in entries if entry["key"] == key), None)
    if target is None:
        if entries and active_key not in {entry["key"] for entry in entries}:
            active_key = entries[0]["key"]
        return {
            "deleted_key": key,
            "active_key": active_key,
            "remaining": len(entries),
            "recoverable_archive": "",
            "already_deleted": True,
        }

    source_dir = history_dir / key
    trash_dir = output_dir / "history_trash"
    trash_dir.mkdir(parents=True, exist_ok=True)
    stamp = beijing_stamp(now, timespec="%Y%m%d_%H%M%S_%f")
    archived = trash_dir / f"{stamp}_{key}"
    shutil.move(str(source_dir), str(archived))

    remaining = _snapshot_entries(history_dir)
    remaining_keys = {entry["key"] for entry in remaining}
    if not remaining:
        active_key = ""
        for filename in ROOT_DATA_FILES:
            target_file = output_dir / filename
            if target_file.is_file():
                target_file.unlink()
    elif active_key not in remaining_keys:
        active_key = remaining[0]["key"]
        _restore_snapshot_to_root(output_dir, active_key)

    _write_history_views(
        output_dir,
        remaining,
        active_key=active_key,
        template_path=template_path,
    )
    return {
        "deleted_key": key,
        "active_key": active_key,
        "remaining": len(remaining),
        "recoverable_archive": str(archived),
        "already_deleted": False,
    }


def publish_history(
    output_dir: Path,
    jobs: Iterable[dict[str, Any]],
    summary: dict[str, Any],
    *,
    template_path: Path,
    project_name: str | None = None,
    now: datetime | None = None,
) -> Path:
    """保存当前快照，并重建根报告和所有历史报告的公司切换器。"""

    ranked = list(jobs)
    key = history_key(summary)
    timestamp = beijing_iso(now)
    history_dir = output_dir / "history"
    snapshot_dir = history_dir / key
    snapshot_dir.mkdir(parents=True, exist_ok=True)

    title = project_name or _report_title(ranked, summary)
    write_json(output_dir / "jobs_ranked.json", ranked)
    write_json(snapshot_dir / "jobs_ranked.json", ranked)
    write_json(snapshot_dir / "crawl_summary.json", summary)
    write_json(
        snapshot_dir / "history_metadata.json",
        {
            "key": key,
            "label": _history_label(ranked, summary),
            "title": title,
            "updated_at": timestamp,
        },
    )

    for filename in SNAPSHOT_FILES:
        source = output_dir / filename
        if source.is_file():
            shutil.copy2(source, snapshot_dir / filename)

    entries = _snapshot_entries(history_dir)
    return _write_history_views(
        output_dir,
        entries,
        active_key=key,
        template_path=template_path,
    )
