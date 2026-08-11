from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable


def _safe_json(value: Any) -> str:
    return (
        json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        .replace("</", "<\\/")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def write_html_report(
    path: Path,
    jobs: Iterable[dict[str, Any]],
    summary: dict[str, Any],
    *,
    template_path: Path,
    project_name: str,
    history: Iterable[dict[str, Any]] = (),
) -> None:
    template = template_path.read_text(encoding="utf-8")
    html = (
        template.replace("__REPORT_TITLE__", project_name)
        .replace("__SUMMARY_JSON__", _safe_json(summary))
        .replace("__JOBS_JSON__", _safe_json(list(jobs)))
        .replace("__HISTORY_JSON__", _safe_json(list(history)))
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(html, encoding="utf-8", newline="\n")
