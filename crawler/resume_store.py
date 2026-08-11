"""在切换招聘来源时安全归档旧断点，避免不同公司的分页文件互相阻塞。"""

from __future__ import annotations

import json
import logging
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

from .source_router import SourceSpec
from .url_parser import PortalConfig


def feishu_resume_identity(config: PortalConfig) -> dict[str, Any]:
    return {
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


def external_resume_identity(spec: SourceSpec) -> dict[str, Any]:
    return {"kind": spec.kind, "host": spec.host}


def _safe_label(value: Any) -> str:
    label = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "unknown"))
    return label.strip("._-")[:80] or "unknown"


def _archive_target(raw_pages_dir: Path, meta: dict[str, Any]) -> Path:
    archive_root = raw_pages_dir.parent / "raw_pages_archive"
    archive_root.mkdir(parents=True, exist_ok=True)
    source = _safe_label(meta.get("host") or meta.get("kind"))
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    target = archive_root / f"{stamp}_{source}"
    suffix = 2
    while target.exists():
        target = archive_root / f"{stamp}_{source}_{suffix}"
        suffix += 1
    return target


def prepare_raw_pages(
    raw_pages_dir: Path,
    expected: dict[str, Any],
    *,
    logger: logging.Logger,
) -> Path | None:
    """来源不匹配时移动整个断点目录；相同来源保持原地续传。"""

    first_page = raw_pages_dir / "page_0001.json"
    if not first_page.exists():
        return None

    meta: dict[str, Any] = {}
    mismatch: list[str] = []
    try:
        envelope = json.loads(first_page.read_text(encoding="utf-8"))
        raw_meta = envelope.get("_crawler") if isinstance(envelope, dict) else None
        if not isinstance(raw_meta, dict):
            mismatch.append("metadata")
        else:
            meta = raw_meta
            mismatch.extend(
                key for key, value in expected.items() if meta.get(key) != value
            )
    except (OSError, json.JSONDecodeError):
        mismatch.append("metadata")

    if not mismatch:
        return None

    output_dir = raw_pages_dir.parent.resolve()
    resolved_raw = raw_pages_dir.resolve()
    if not resolved_raw.is_relative_to(output_dir):
        raise RuntimeError("断点目录不在输出目录内，拒绝归档")

    target = _archive_target(raw_pages_dir, meta)
    shutil.move(str(resolved_raw), str(target))
    logger.info(
        "旧断点来源不同，已归档到 %s（不匹配：%s）",
        target.relative_to(output_dir),
        "、".join(mismatch),
    )
    return target
