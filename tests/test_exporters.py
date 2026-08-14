import json
from datetime import datetime, timezone
from pathlib import Path

from openpyxl import load_workbook

from exporters.csv_exporter import write_ranked_csv
from exporters.excel_exporter import write_ranked_xlsx
from exporters.history_exporter import (
    delete_history_snapshot,
    history_key,
    publish_history,
)
from exporters.html_report import write_html_report

ROOT = Path(__file__).resolve().parents[1]


def _ranked_job():
    return {
        "rank": 1,
        "id": "fixture-001",
        "title": "脱敏系统工程师",
        "cities": ["上海"],
        "job_function": "智能驾驶",
        "total_score": 85,
        "recommendation": "重点推荐",
        "direction_score": 30,
        "skill_score": 22,
        "experience_score": 15,
        "education_score": 9,
        "career_value_score": 5,
        "hard_requirement_score": 4,
        "matched_points": ["系统集成"],
        "gaps": [],
        "hard_risks": [],
        "description": "岗位职责",
        "requirement": "任职要求",
        "source_url": "https://example.jobs.feishu.cn/referral/campus/position/fixture-001/detail?project=123",
        "recommendation_reason": "方向匹配：系统集成",
    }


def test_csv_xlsx_and_html_are_generated_offline(tmp_path: Path):
    jobs = [_ranked_job()]
    rules = {
        "version": "fixture",
        "weights": {"direction": 30},
        "recommendation_thresholds": [[80, "重点推荐"]],
    }
    profile = {"education": "脱敏硕士"}
    write_ranked_csv(tmp_path / "jobs_ranked.csv", jobs)
    write_ranked_xlsx(
        tmp_path / "jobs_ranked.xlsx", jobs, rules=rules, profile=profile
    )
    write_html_report(
        tmp_path / "report.html",
        jobs,
        {
            "server_count": 1,
            "actual_count": 1,
            "unique_count": 1,
            "missing_count": 0,
            "failed_pages": [],
        },
        template_path=ROOT / "templates" / "report.html",
        project_name="脱敏报告",
    )

    workbook = load_workbook(tmp_path / "jobs_ranked.xlsx", read_only=False)
    sheet = workbook["岗位排名"]
    assert sheet.freeze_panes == "A2"
    assert sheet["A1"].value == "排名"
    assert sheet["P2"].value == "ID fixture-001"
    assert sheet["Q2"].value == "打开岗位"
    assert sheet["Q2"].hyperlink.target.startswith("https://example.jobs.feishu.cn/")

    html = (tmp_path / "report.html").read_text(encoding="utf-8")
    assert "__JOBS_JSON__" not in html
    assert "https://cdn" not in html
    assert "脱敏系统工程师" in html
    assert "不建议优先投递" not in html
    assert "filtered.slice(0, 20)" not in html


def test_history_reports_switch_between_companies(tmp_path: Path):
    template = ROOT / "templates" / "report.html"
    first = [_ranked_job()]
    publish_history(
        tmp_path,
        first,
        {
            "source": {
                "kind": "feishu",
                "host": "first.jobs.feishu.cn",
                "company": "甲公司",
                "website_path": "campus",
            },
            "server_count": 1,
            "actual_count": 1,
            "unique_count": 1,
            "failed_pages": [],
        },
        template_path=template,
        project_name="甲公司报告",
    )
    second_job = {**_ranked_job(), "id": "fixture-002", "title": "乙公司岗位"}
    publish_history(
        tmp_path,
        [second_job],
        {
            "source": {
                "kind": "oppo",
                "host": "careers.oppo.com",
                "company": "乙公司",
            },
            "server_count": 1,
            "actual_count": 1,
            "unique_count": 1,
            "failed_pages": [],
        },
        template_path=template,
        project_name="乙公司报告",
    )

    index = (tmp_path / "history" / "index.json").read_text(encoding="utf-8")
    root_html = (tmp_path / "report.html").read_text(encoding="utf-8")
    first_html = next(
        (tmp_path / "history").glob("first.jobs.feishu.cn__*/report.html")
    ).read_text(encoding="utf-8")
    assert "甲公司" in index and "乙公司" in index
    assert "甲公司" in root_html and "乙公司" in root_html
    assert "甲公司" in first_html and "乙公司" in first_html
    assert root_html.count('"active":true') == 1


def test_history_report_displays_all_timestamps_in_beijing_time(tmp_path: Path):
    template = ROOT / "templates" / "report.html"
    publish_history(
        tmp_path,
        [_ranked_job()],
        {
            "source": {
                "kind": "generic",
                "host": "time.example.test",
                "company": "时间测试公司",
            },
            "server_count": 1,
            "actual_count": 1,
            "unique_count": 1,
            "failed_pages": [],
        },
        template_path=template,
        now=datetime(2026, 8, 14, 1, 2, 3, tzinfo=timezone.utc),
    )

    index = json.loads(
        (tmp_path / "history" / "index.json").read_text(encoding="utf-8")
    )
    report = (tmp_path / "report.html").read_text(encoding="utf-8")

    assert index[0]["updated_at"] == "2026-08-14T09:02:03+08:00"
    assert '"updated_at_display":"2026-08-14 09:02:03 北京时间"' in report
    assert '.custom-trigger[aria-expanded="true"] .dropdown-chevron' in report


def test_delete_current_history_restores_previous_snapshot(tmp_path: Path):
    template = ROOT / "templates" / "report.html"
    first_summary = {
        "source": {
            "kind": "generic",
            "host": "first.example.test",
            "company": "甲公司",
        },
        "server_count": 1,
        "actual_count": 1,
        "unique_count": 1,
        "failed_pages": [],
    }
    second_summary = {
        "source": {
            "kind": "generic",
            "host": "second.example.test",
            "company": "乙公司",
        },
        "server_count": 1,
        "actual_count": 1,
        "unique_count": 1,
        "failed_pages": [],
    }
    publish_history(
        tmp_path,
        [_ranked_job()],
        first_summary,
        template_path=template,
    )
    publish_history(
        tmp_path,
        [{**_ranked_job(), "id": "second", "title": "乙公司岗位"}],
        second_summary,
        template_path=template,
    )

    result = delete_history_snapshot(
        tmp_path,
        history_key(second_summary),
        template_path=template,
    )

    assert result["remaining"] == 1
    assert not (tmp_path / "history" / history_key(second_summary)).exists()
    assert list((tmp_path / "history_trash").iterdir())
    assert "甲公司" in (tmp_path / "report.html").read_text(encoding="utf-8")
    restored = (tmp_path / "crawl_summary.json").read_text(encoding="utf-8")
    assert "甲公司" in restored and "乙公司" not in restored
    last_result = delete_history_snapshot(
        tmp_path,
        history_key(first_summary),
        template_path=template,
    )
    assert last_result["remaining"] == 0
    assert not (tmp_path / "crawl_summary.json").exists()
    assert not (tmp_path / "jobs_ranked.json").exists()
    empty_report = (tmp_path / "report.html").read_text(encoding="utf-8")
    assert "暂无历史分析" in empty_report

    repeated = delete_history_snapshot(
        tmp_path,
        history_key(first_summary),
        template_path=template,
    )
    assert repeated["already_deleted"] is True
    assert repeated["remaining"] == 0
    assert len(list((tmp_path / "history_trash").iterdir())) == 2


def test_republish_same_history_key_overwrites_in_place(tmp_path: Path):
    template = ROOT / "templates" / "report.html"
    summary = {
        "source": {
            "kind": "baidu",
            "host": "talent.baidu.com",
            "company": "百度",
        },
        "server_count": 1,
        "actual_count": 1,
        "unique_count": 1,
        "failed_pages": [],
    }
    publish_history(
        tmp_path,
        [{**_ranked_job(), "title": "旧分析岗位"}],
        summary,
        template_path=template,
        now=None,
    )
    publish_history(
        tmp_path,
        [{**_ranked_job(), "title": "新分析岗位"}],
        summary,
        template_path=template,
        now=None,
    )

    index = json.loads(
        (tmp_path / "history" / "index.json").read_text(encoding="utf-8")
    )
    assert len(index) == 1
    assert index[0]["key"] == history_key(summary)
    root_jobs = json.loads(
        (tmp_path / "jobs_ranked.json").read_text(encoding="utf-8")
    )
    snapshot_jobs = json.loads(
        (
            tmp_path
            / "history"
            / history_key(summary)
            / "jobs_ranked.json"
        ).read_text(encoding="utf-8")
    )
    assert root_jobs[0]["title"] == "新分析岗位"
    assert snapshot_jobs[0]["title"] == "新分析岗位"
