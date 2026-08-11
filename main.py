#!/usr/bin/env python3
"""多来源校招岗位采集与个人匹配分析工具。"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from crawler.feishu_api import CrawlResult, crawl_with_api
from crawler.feishu_browser import BrowserCrawlError, crawl_with_browser
from crawler.generic_browser import crawl_with_generic_browser
from crawler.campus_filter import filter_campus_year
from crawler.normalizer import normalize_external_jobs, normalize_jobs
from crawler.resume_store import (
    external_resume_identity,
    feishu_resume_identity,
    prepare_raw_pages,
)
from crawler.security import configure_logging, sanitize_text
from crawler.site_adapters import crawl_source
from crawler.source_router import FEISHU_COMPANIES, SourceSpec, detect_source
from crawler.url_parser import (
    PortalConfig,
    URLParseError,
    for_full_crawl,
    parse_recruitment_url,
)
from exporters.csv_exporter import write_ranked_csv
from exporters.excel_exporter import write_ranked_xlsx
from exporters.history_exporter import publish_history
from exporters.json_exporter import write_json
from matcher.scorer import load_json, rank_jobs

ROOT = Path(__file__).resolve().parent
DEFAULT_PROFILE = ROOT / "config" / "user_profile.json"
DEFAULT_RULES = ROOT / "config" / "scoring_rules.json"
DEFAULT_OUTPUT = ROOT / "output"
REPORT_TEMPLATE = ROOT / "templates" / "report.html"


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="采集招聘网站全量岗位，筛选目标届校招并生成可解释排名"
    )
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--url", help="完整招聘岗位列表 URL")
    source.add_argument("--input", type=Path, help="已有 jobs_raw.json")
    parser.add_argument("--crawl-only", action="store_true", help="只采集并规范化")
    parser.add_argument("--analyze-only", action="store_true", help="只分析已有 JSON")
    parser.add_argument(
        "--profile", type=Path, default=DEFAULT_PROFILE, help="个人画像 JSON"
    )
    parser.add_argument(
        "--rules", type=Path, default=DEFAULT_RULES, help="评分规则 JSON"
    )
    parser.add_argument(
        "--output-dir", type=Path, default=DEFAULT_OUTPUT, help="输出目录"
    )
    parser.add_argument("--limit", type=int, default=10, help="接口每页岗位数")
    parser.add_argument(
        "--browser-mode", action="store_true", help="强制使用 Playwright 浏览器兜底"
    )
    parser.add_argument(
        "--headless-browser",
        action="store_true",
        help=argparse.SUPPRESS,
    )
    parser.add_argument("--verbose", action="store_true", help="显示调试日志")
    return parser


def _load_list(path: Path) -> list[dict[str, Any]]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, list) or any(not isinstance(item, dict) for item in value):
        raise ValueError(f"输入文件必须是岗位对象数组：{path}")
    return value


def _config_from_summary(input_path: Path) -> PortalConfig:
    summary_path = input_path.parent / "crawl_summary.json"
    if not summary_path.exists():
        raise ValueError(
            "分析原始飞书 JSON 时需要同目录 crawl_summary.json 才能恢复来源信息"
        )
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    source = summary.get("source") if isinstance(summary, dict) else None
    if not isinstance(source, dict):
        raise ValueError("crawl_summary.json 缺少 source 配置")
    host = str(source.get("host") or "")
    project = str(source.get("project_id") or "")
    website_path = str(source.get("website_path") or "index")
    query_values: dict[str, str] = {}
    if project:
        query_values["project"] = project
    categories = source.get("category_ids") or []
    if not project and isinstance(categories, list) and categories:
        query_values["category"] = ",".join(str(value) for value in categories)
    query = urlencode(query_values)
    suffix = f"?{query}" if query else ""
    return parse_recruitment_url(
        f"https://{host}/{website_path}/position{suffix}"
    )


def _summary_payload(
    result: CrawlResult,
    config: PortalConfig,
    *,
    api_fallback: dict[str, Any] | None = None,
) -> dict[str, Any]:
    payload = result.summary()
    payload["source"] = {
        "host": config.host,
        "project_id": config.project_id,
        "category_ids": list(config.category_ids),
        "location_codes": list(config.location_codes),
        "job_function_ids": list(config.job_function_ids),
        "keyword": config.keyword,
        "website_path": config.website_path,
        "portal_type": config.portal_type,
        "portal_channel": config.portal_channel,
        "source_url": config.source_url,
    }
    if api_fallback:
        payload["api_fallback"] = api_fallback
    return payload


def _external_summary_payload(
    result: CrawlResult,
    spec: SourceSpec,
) -> dict[str, Any]:
    payload = result.summary()
    payload["source"] = {
        "kind": spec.kind,
        "host": spec.host,
        "company": result.detected_company or spec.company,
        "source_url": spec.source_url,
        "slug": spec.slug,
        "tenant": spec.tenant,
        "site": spec.site,
        "org_id": spec.org_id,
        "site_id": spec.site_id,
    }
    return payload


def _profile_graduation_year(profile: dict[str, Any]) -> int:
    education = profile.get("education")
    if isinstance(education, dict):
        value = education.get("graduation_year")
        if isinstance(value, int) and 2000 <= value <= 2100:
            return value
    return 2027


def _refresh_known_company(summary: dict[str, Any]) -> None:
    source = summary.get("source")
    if not isinstance(source, dict):
        return
    host = str(source.get("host") or "").lower()
    if host in FEISHU_COMPANIES:
        source["company"] = FEISHU_COMPANIES[host]


def _crawl(
    config: PortalConfig,
    output_dir: Path,
    *,
    force_browser: bool,
    headless_browser: bool,
    limit: int,
    logger: Any,
) -> CrawlResult:
    raw_pages = output_dir / "raw_pages"
    if force_browser:
        return crawl_with_browser(
            config,
            raw_pages,
            profile_dir=ROOT / ".browser-profile" / config.host,
            limit=limit,
            headless=headless_browser,
            logger=logger,
        )

    api_result = crawl_with_api(config, raw_pages, limit=limit, logger=logger)
    if api_result.complete:
        return api_result
    logger.info(
        "直接接口不可用，自动切换浏览器兜底：%s",
        "；".join(api_result.errors) or "未知原因",
    )
    try:
        browser_result = crawl_with_browser(
            config,
            raw_pages,
            profile_dir=ROOT / ".browser-profile" / config.host,
            limit=limit,
            headless=headless_browser,
            logger=logger,
        )
    except BrowserCrawlError as exc:
        api_result.errors.append(f"浏览器兜底失败：{sanitize_text(str(exc))}")
        return api_result.finalize()
    browser_result.warnings.insert(
        0, "直接接口未完成，已切换浏览器兜底"
    )
    browser_result.warnings.extend(
        f"直接接口：{error}" for error in api_result.errors
    )
    return browser_result


def _analyze_and_export(
    normalized: list[dict[str, Any]],
    profile: dict[str, Any],
    rules: dict[str, Any],
    output_dir: Path,
    summary: dict[str, Any],
    logger: Any,
) -> list[dict[str, Any]]:
    ranked = rank_jobs(normalized, profile, rules)
    write_ranked_csv(output_dir / "jobs_ranked.csv", ranked)
    write_ranked_xlsx(
        output_dir / "jobs_ranked.xlsx",
        ranked,
        rules=rules,
        profile=profile,
    )
    subject_name = next(
        (str(job.get("subject_name")) for job in ranked if job.get("subject_name")),
        "校招岗位",
    )
    source = summary.get("source") if isinstance(summary, dict) else {}
    company = str(source.get("company") or "") if isinstance(source, dict) else ""
    report_title = (
        f"{company}校招岗位个人匹配报告"
        if company
        else f"{subject_name}个人匹配报告"
    )
    publish_history(
        output_dir,
        ranked,
        summary,
        template_path=REPORT_TEMPLATE,
        project_name=report_title,
    )
    logger.info("最推荐岗位：%s", "、".join(job["title"] for job in ranked[:3]))
    return ranked


@contextmanager
def _exclusive_output_run(output_dir: Path, *, wait_timeout: float = 0):
    """Prevent two launcher/CLI processes from mixing one output directory."""

    output_dir.mkdir(parents=True, exist_ok=True)
    lock_path = output_dir / ".job-finder.lock"
    handle = lock_path.open("a+b")
    acquired = False
    try:
        if handle.seek(0, os.SEEK_END) == 0:
            handle.write(b"\0")
            handle.flush()
        deadline = time.monotonic() + max(0, wait_timeout)
        while True:
            handle.seek(0)
            try:
                if os.name == "nt":
                    import msvcrt

                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl

                    fcntl.flock(
                        handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB
                    )
                acquired = True
                break
            except OSError as exc:
                if time.monotonic() >= deadline:
                    raise RuntimeError(
                        "已有任务正在写入同一 output 目录，请等待当前任务结束后再试"
                    ) from exc
                time.sleep(min(0.25, max(0, deadline - time.monotonic())))
        yield
    finally:
        try:
            if acquired:
                handle.seek(0)
            if acquired and os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            elif acquired:
                import fcntl

                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        handle.close()


def _run_locked(args: argparse.Namespace) -> int:
    logger = configure_logging(args.verbose)
    if args.crawl_only and args.analyze_only:
        raise ValueError("--crawl-only 与 --analyze-only 不能同时使用")
    if args.analyze_only and not args.input:
        raise ValueError("--analyze-only 必须与 --input 一起使用")
    if args.crawl_only and not args.url:
        raise ValueError("--crawl-only 必须与 --url 一起使用")
    if args.browser_mode and not args.url:
        raise ValueError("--browser-mode 必须与 --url 一起使用")
    if args.limit <= 0:
        raise ValueError("--limit 必须大于 0")

    output_dir = args.output_dir.resolve()
    output_dir.mkdir(parents=True, exist_ok=True)
    profile_path = args.profile.resolve()
    if not profile_path.exists():
        if profile_path == DEFAULT_PROFILE.resolve():
            raise FileNotFoundError(
                "未找到 config/user_profile.json。请先复制 "
                "config/user_profile.example.json，并按实际情况修改。"
            )
        raise FileNotFoundError(f"未找到个人画像文件：{profile_path}")
    profile = load_json(profile_path)
    rules = load_json(args.rules.resolve())

    if args.input:
        input_path = args.input.resolve()
        input_jobs = _load_list(input_path)
        graduation_year = _profile_graduation_year(profile)
        campus = filter_campus_year(input_jobs, graduation_year)
        raw_jobs = campus.jobs
        if raw_jobs and isinstance(raw_jobs[0].get("cities"), list):
            normalized = raw_jobs
        else:
            summary_path = input_path.parent / "crawl_summary.json"
            if not summary_path.exists():
                raise ValueError(
                    "分析未规范化 JSON 时需要同目录 crawl_summary.json 恢复来源"
                )
            input_summary = json.loads(summary_path.read_text(encoding="utf-8"))
            source_info = input_summary.get("source") or {}
            kind = str(source_info.get("kind") or "feishu")
            if kind == "feishu":
                config = _config_from_summary(input_path)
                normalized = normalize_jobs(raw_jobs, config)
            else:
                normalized = normalize_external_jobs(
                    raw_jobs,
                    kind=kind,
                    source_pages={},
                    source_url=str(source_info.get("source_url") or ""),
                )
        summary_path = input_path.parent / "crawl_summary.json"
        if summary_path.exists():
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        else:
            summary = {
                "mode": "input",
                "server_count": len(raw_jobs),
                "actual_count": len(raw_jobs),
                "unique_count": len(normalized),
                "missing_count": 0,
                "failed_pages": [],
            }
        _refresh_known_company(summary)
        existing_excluded = int(summary.get("campus_excluded_count") or 0)
        existing_internships = int(
            summary.get("campus_internship_excluded_count") or 0
        )
        input_is_full_collection = input_path.name == "jobs_all_raw.json"
        summary.update(
            {
                "campus_target_year": graduation_year,
                "campus_target_count": len(raw_jobs),
                "campus_excluded_count": (
                    campus.excluded_count
                    if input_is_full_collection
                    else max(existing_excluded, campus.excluded_count)
                ),
                "campus_year_uncertain_count": campus.uncertain_count,
                "campus_internship_excluded_count": (
                    campus.internship_excluded_count
                    if input_is_full_collection
                    else max(
                        existing_internships,
                        campus.internship_excluded_count,
                    )
                ),
                "campus_year_conflict_count": campus.year_conflict_count,
            }
        )
        output_all_raw = output_dir / "jobs_all_raw.json"
        input_all_raw = input_path.parent / "jobs_all_raw.json"
        if input_all_raw.is_file():
            if input_all_raw.resolve() != output_all_raw:
                shutil.copy2(input_all_raw, output_all_raw)
        elif input_path != output_all_raw:
            write_json(output_all_raw, input_jobs)
        write_json(output_dir / "jobs_raw.json", raw_jobs)
        write_json(output_dir / "jobs_normalized.json", normalized)
        write_json(output_dir / "crawl_summary.json", summary)
    else:
        spec = detect_source(args.url)
        logger.info("识别为 %s，开始采集全量岗位：%s", spec.kind, spec.source_url)
        if spec.kind == "feishu":
            config = for_full_crawl(parse_recruitment_url(args.url))
            prepare_raw_pages(
                output_dir / "raw_pages",
                feishu_resume_identity(config),
                logger=logger,
            )
            result = _crawl(
                config,
                output_dir,
                force_browser=args.browser_mode,
                headless_browser=args.headless_browser,
                limit=args.limit,
                logger=logger,
            )
            summary = _summary_payload(result, config)
            summary["source"]["kind"] = "feishu"
            summary["source"]["company"] = spec.company
        else:
            prepare_raw_pages(
                output_dir / "raw_pages",
                external_resume_identity(spec),
                logger=logger,
            )
            if args.browser_mode or spec.kind in {"generic", "bytedance"}:
                result = crawl_with_generic_browser(
                    spec,
                    output_dir / "raw_pages",
                    profile_dir=ROOT / ".browser-profile" / spec.host,
                    headless=args.headless_browser,
                    logger=logger,
                )
            else:
                try:
                    result = crawl_source(
                        spec,
                        output_dir / "raw_pages",
                        logger=logger,
                    )
                except Exception as exc:
                    direct_error = sanitize_text(str(exc))
                    logger.warning(
                        "专用采集器未完成，准备使用通用浏览器兜底：%s",
                        direct_error,
                    )
                    result = crawl_with_generic_browser(
                        spec,
                        output_dir / "raw_pages",
                        profile_dir=ROOT / ".browser-profile" / spec.host,
                        headless=args.headless_browser,
                        logger=logger,
                    )
                    result.warnings.insert(
                        0, f"专用采集器失败，已切换通用浏览器：{direct_error}"
                    )
            summary = _external_summary_payload(result, spec)

        write_json(output_dir / "jobs_all_raw.json", result.raw_jobs)
        graduation_year = _profile_graduation_year(profile)
        campus = filter_campus_year(result.raw_jobs, graduation_year)
        filtered_jobs = campus.jobs
        write_json(output_dir / "jobs_raw.json", filtered_jobs)
        if spec.kind == "feishu":
            normalized = normalize_jobs(
                filtered_jobs, config, result.source_pages
            )
        else:
            normalized = normalize_external_jobs(
                filtered_jobs,
                kind=spec.kind,
                source_pages=result.source_pages,
                source_url=spec.source_url,
            )
        summary.update(
            {
                "all_jobs_count": result.unique_count,
                "campus_target_year": graduation_year,
                "campus_target_count": len(filtered_jobs),
                "campus_excluded_count": campus.excluded_count,
                "campus_year_uncertain_count": campus.uncertain_count,
                "campus_internship_excluded_count": (
                    campus.internship_excluded_count
                ),
                "campus_year_conflict_count": campus.year_conflict_count,
            }
        )
        write_json(output_dir / "jobs_normalized.json", normalized)
        write_json(output_dir / "crawl_summary.json", summary)
        logger.info(
            "采集统计：服务端 %s，实际 %s，去重 %s；筛出 %s 届校招 %s；"
            "排除实习 %s；年份冲突保留 %s；缺失 %s，失败页 %s",
            result.server_count,
            result.actual_count,
            result.unique_count,
            graduation_year,
            len(filtered_jobs),
            campus.internship_excluded_count,
            campus.year_conflict_count,
            result.missing_count,
            result.failed_pages or "无",
        )
        if args.crawl_only:
            return 0 if result.complete else 2
        if not result.complete:
            logger.error("采集未完成，已保留断点和统计；本次不生成排名")
            return 2

    _analyze_and_export(normalized, profile, rules, output_dir, summary, logger)
    return 0


def run(args: argparse.Namespace) -> int:
    output_dir = args.output_dir.resolve()
    # 网页或另一个启动器刚结束写入时排队等待，避免把正常的重分析
    # 误报成启动失败；真正的并发写入仍由同一把进程锁隔离。
    with _exclusive_output_run(output_dir, wait_timeout=600):
        return _run_locked(args)


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        return run(args)
    except (URLParseError, ValueError, OSError, json.JSONDecodeError, RuntimeError) as exc:
        logger = configure_logging(getattr(args, "verbose", False))
        logger.error("%s", sanitize_text(str(exc)))
        return 1


if __name__ == "__main__":
    sys.exit(main())
