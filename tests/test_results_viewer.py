import json
import os
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

import results_viewer
from exporters.history_exporter import publish_history


def _summary(host, company):
    return {
        "source": {
            "kind": "generic",
            "host": host,
            "company": company,
            "source_url": f"https://{host}/campus",
        },
        "server_count": 1,
        "actual_count": 1,
        "unique_count": 1,
        "missing_count": 0,
        "failed_pages": [],
        "complete": True,
    }


def _job(identifier, title):
    return {
        "rank": 1,
        "id": identifier,
        "title": title,
        "cities": ["上海"],
        "job_function": "车辆控制",
        "total_score": 80,
        "recommendation": "重点推荐",
        "direction_score": 24,
        "skill_score": 20,
        "experience_score": 16,
        "education_score": 10,
        "career_value_score": 7,
        "hard_requirement_score": 3,
        "matched_points": ["车辆控制"],
        "gaps": [],
        "hard_risks": [],
        "description": "职责",
        "requirement": "要求",
        "source_url": "https://jobs.example.test/detail",
        "recommendation_reason": "方向匹配",
    }


def test_local_viewer_deletes_history_with_same_origin_header(tmp_path, monkeypatch):
    template = results_viewer.ROOT / "templates" / "report.html"
    publish_history(
        tmp_path,
        [_job("first", "甲岗位")],
        _summary("first.example.test", "甲公司"),
        template_path=template,
    )
    publish_history(
        tmp_path,
        [_job("second", "乙岗位")],
        _summary("second.example.test", "乙公司"),
        template_path=template,
    )
    monkeypatch.setattr(results_viewer, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(results_viewer, "REPORT_TEMPLATE", template)

    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        results_viewer.ReportRequestHandler,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        request = urllib.request.Request(
            (
                f"http://127.0.0.1:{server.server_address[1]}"
                "/api/history/second.example.test"
            ),
            method="DELETE",
            headers={"X-Job-Finder": "history-delete"},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            payload = json.load(response)
        last_request = urllib.request.Request(
            (
                f"http://127.0.0.1:{server.server_address[1]}"
                "/api/history/first.example.test"
            ),
            method="DELETE",
            headers={"X-Job-Finder": "history-delete"},
        )
        with urllib.request.urlopen(last_request, timeout=5) as response:
            last_payload = json.load(response)
        with urllib.request.urlopen(last_request, timeout=5) as response:
            repeated_payload = json.load(response)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert payload["ok"] is True
    assert payload["remaining"] == 1
    assert last_payload["ok"] is True
    assert last_payload["remaining"] == 0
    assert repeated_payload["ok"] is True
    assert repeated_payload["already_deleted"] is True
    assert len(list((tmp_path / "history_trash").iterdir())) == 2
    assert "暂无历史分析" in (
        tmp_path / "report.html"
    ).read_text(encoding="utf-8")


def test_local_viewer_reads_and_saves_profile_then_recalculates(tmp_path, monkeypatch):
    profile_path = tmp_path / "user_profile.json"
    profile_path.write_text(
        json.dumps({"career_goal": {"primary_directions": ["控制"], "primary_target_role": "测试工程师"}, "education": {}, "technical_skills": {}}, ensure_ascii=False),
        encoding="utf-8",
    )
    monkeypatch.setattr(results_viewer.job_finder, "DEFAULT_PROFILE", profile_path)
    monkeypatch.setattr(results_viewer, "OUTPUT_DIR", tmp_path)
    (tmp_path / "jobs_raw.json").write_text("[]", encoding="utf-8")
    recalculated = []

    def fake_run(args):
        recalculated.append(args.input)
        return 0

    monkeypatch.setattr(results_viewer.job_finder, "run", fake_run)
    server = ThreadingHTTPServer(("127.0.0.1", 0), results_viewer.ReportRequestHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        with urllib.request.urlopen(f"{base}/api/profile", timeout=5) as response:
            initial = json.load(response)
        request = urllib.request.Request(
            f"{base}/api/profile",
            method="POST",
            data=json.dumps(
                {
                    "profile": {
                        "career_goal": {
                            "primary_target_role": "系统集成工程师",
                            "primary_directions": ["智能驾驶"],
                            "preferred_industries": ["智能汽车"],
                        },
                        "education": {"graduate_school": "示例大学"},
                        "technical_skills": {"strong": ["Python"]},
                    }
                },
                ensure_ascii=False,
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-Job-Finder": "profile-save"},
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            saved = json.load(response)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    assert initial["ok"] is True
    assert saved["ok"] is True
    assert saved["profile"]["career_goal"]["primary_target_role"] == "系统集成工程师"
    assert saved["profile"]["career_goal"]["preferred_industries"] == ["智能汽车"]
    assert saved["profile"]["education"]["graduate_school"] == "示例大学"
    assert recalculated == [tmp_path / "jobs_raw.json"]


def test_local_viewer_starts_analysis_and_reports_completion(tmp_path, monkeypatch):
    captured = {}

    def fake_run(args):
        captured["url"] = args.url
        captured["output_dir"] = args.output_dir
        return 0

    monkeypatch.setattr(results_viewer, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(results_viewer.job_finder, "run", fake_run)
    monkeypatch.setattr(
        results_viewer,
        "ANALYSIS_TASK",
        results_viewer.AnalysisTaskManager(),
    )

    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        results_viewer.ReportRequestHandler,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        body = json.dumps(
            {"url": "https://jobs.example.test/campus?project=2027"}
        ).encode("utf-8")
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/analysis",
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-Job-Finder": "analysis-start",
            },
        )
        with urllib.request.urlopen(request, timeout=5) as response:
            accepted = json.load(response)

        status = {}
        for _ in range(100):
            with urllib.request.urlopen(
                (
                    f"http://127.0.0.1:{server.server_address[1]}"
                    "/api/analysis/status"
                ),
                timeout=5,
            ) as response:
                status = json.load(response)
            if status["status"] != "running":
                break
            time.sleep(0.01)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert accepted["status"] == "running"
    assert status["ok"] is True
    assert status["status"] == "succeeded"
    assert status["report"] == "/report.html"
    assert captured == {
        "url": "https://jobs.example.test/campus?project=2027",
        "output_dir": tmp_path,
    }


def test_local_viewer_rejects_unsafe_analysis_request(tmp_path, monkeypatch):
    monkeypatch.setattr(results_viewer, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(
        results_viewer,
        "ANALYSIS_TASK",
        results_viewer.AnalysisTaskManager(),
    )
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        results_viewer.ReportRequestHandler,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        body = json.dumps({"url": "http://jobs.example.test/campus"}).encode(
            "utf-8"
        )
        request = urllib.request.Request(
            f"http://127.0.0.1:{server.server_address[1]}/api/analysis",
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-Job-Finder": "analysis-start",
            },
        )
        try:
            urllib.request.urlopen(request, timeout=5)
            raise AssertionError("unsafe URL should be rejected")
        except urllib.error.HTTPError as exc:
            status_code = exc.code
            payload = json.load(exc)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert status_code == 400
    assert payload["ok"] is False
    assert "https://" in payload["message"]


def test_viewer_builds_an_empty_start_page(tmp_path, monkeypatch):
    template = results_viewer.ROOT / "templates" / "report.html"
    monkeypatch.setattr(results_viewer, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(results_viewer, "REPORT_TEMPLATE", template)

    report = results_viewer.ensure_report()
    html = report.read_text(encoding="utf-8")

    assert report == tmp_path / "report.html"
    assert "启动校招分析" in html
    assert 'data-view-panel="start"' in html
    assert "AI 辅助导入" in html
    assert 'id="profile-prompt-content"' in html
    assert 'id="profile-import-json"' in html
    assert 'id="validate-profile-import"' in html


def test_viewer_rebuilds_saved_reports_when_template_is_newer(
    tmp_path,
    monkeypatch,
):
    source_template = results_viewer.ROOT / "templates" / "report.html"
    template = tmp_path / "report-template.html"
    template.write_text(source_template.read_text(encoding="utf-8"), encoding="utf-8")
    publish_history(
        tmp_path,
        [_job("first", "甲岗位")],
        _summary("first.example.test", "甲公司"),
        template_path=template,
    )
    report = tmp_path / "report.html"
    report_mtime = report.stat().st_mtime
    template.write_text(
        template.read_text(encoding="utf-8").replace("职荐雷达", "新版职荐雷达"),
        encoding="utf-8",
    )
    template.touch()
    if template.stat().st_mtime <= report_mtime:
        template_mtime = report_mtime + 1
        os.utime(template, (template_mtime, template_mtime))

    monkeypatch.setattr(results_viewer, "OUTPUT_DIR", tmp_path)
    monkeypatch.setattr(results_viewer, "REPORT_TEMPLATE", template)

    rebuilt = results_viewer.ensure_report()

    assert "新版职荐雷达" in rebuilt.read_text(encoding="utf-8")
    assert "新版职荐雷达" in (
        tmp_path / "history" / "first.example.test" / "report.html"
    ).read_text(encoding="utf-8")


def test_report_url_contains_current_report_version(tmp_path, monkeypatch):
    report = tmp_path / "report.html"
    report.write_text("current report", encoding="utf-8")
    monkeypatch.setattr(results_viewer, "OUTPUT_DIR", tmp_path)

    url = results_viewer._report_url(port=9876)

    assert url == (
        "http://127.0.0.1:9876/report.html"
        f"?v={report.stat().st_mtime_ns}&local=1"
    )


def test_viewer_disables_browser_cache_for_report(tmp_path, monkeypatch):
    (tmp_path / "report.html").write_text("current report", encoding="utf-8")
    monkeypatch.setattr(results_viewer, "OUTPUT_DIR", tmp_path)
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        results_viewer.ReportRequestHandler,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{server.server_address[1]}/report.html",
            timeout=5,
        ) as response:
            cache_control = response.headers.get("Cache-Control")
            pragma = response.headers.get("Pragma")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)

    assert cache_control == "no-store, no-cache, must-revalidate, max-age=0"
    assert pragma == "no-cache"


def test_viewer_server_refuses_to_share_an_occupied_port():
    first = results_viewer.ExclusiveThreadingHTTPServer(
        ("127.0.0.1", 0),
        results_viewer.ReportRequestHandler,
    )
    port = int(first.server_address[1])
    try:
        with pytest.raises(OSError):
            results_viewer.ExclusiveThreadingHTTPServer(
                ("127.0.0.1", port),
                results_viewer.ReportRequestHandler,
            )
    finally:
        first.server_close()


def test_health_check_rejects_viewer_without_beijing_time_capability():
    class OldViewerHandler(results_viewer.ReportRequestHandler):
        def do_GET(self):
            if self.path == "/api/health":
                self._json(
                    200,
                    {
                        "product": "job-finder-results",
                        "ok": True,
                        "api_version": 2,
                        "capabilities": [
                            "analysis-start",
                            "history-delete",
                            "profile-local",
                        ],
                    },
                )
                return
            super().do_GET()

    server = ThreadingHTTPServer(("127.0.0.1", 0), OldViewerHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert results_viewer._health_ok(server.server_address[1]) is False
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_health_check_accepts_current_viewer_capabilities():
    server = ThreadingHTTPServer(
        ("127.0.0.1", 0),
        results_viewer.ReportRequestHandler,
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        assert results_viewer._health_ok(server.server_address[1]) is True
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
