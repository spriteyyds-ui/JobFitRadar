import json
import threading
import time

import main
import pytest


def _write_json(path, value):
    path.write_text(
        json.dumps(value, ensure_ascii=False),
        encoding="utf-8",
    )


def test_analyze_only_replaces_stale_all_jobs_with_input_sibling(tmp_path):
    source = tmp_path / "source"
    output = tmp_path / "output"
    source.mkdir()
    output.mkdir()

    target_job = {
        "id": "target",
        "title": "2027届校园招聘-车辆控制工程师",
        "description": "负责车辆控制和系统集成。",
        "requirement": "本科及以上，熟悉 C++。",
        "cities": ["上海"],
        "job_function": "车辆控制",
        "job_function_parent": "",
        "required_degree_code": 1,
        "subject_name": "2027届校园招聘",
        "source_url": "https://jobs.example.test/target",
    }
    internship = {
        **target_job,
        "id": "intern",
        "title": "2027届实习-车辆控制工程师",
        "_source_scope": "实习",
    }
    _write_json(source / "jobs_raw.json", [target_job])
    _write_json(source / "jobs_all_raw.json", [target_job, internship])
    _write_json(
        source / "crawl_summary.json",
        {
            "mode": "fixture",
            "server_count": 2,
            "actual_count": 2,
            "unique_count": 2,
            "missing_count": 0,
            "failed_pages": [],
            "source": {
                "kind": "generic",
                "host": "jobs.example.test",
                "company": "示例公司",
                "source_url": "https://jobs.example.test/campus",
            },
        },
    )
    _write_json(output / "jobs_all_raw.json", [{"id": "stale-company"}])

    args = main.build_parser().parse_args(
        [
            "--input",
            str(source / "jobs_raw.json"),
            "--analyze-only",
            "--output-dir",
            str(output),
        ]
    )

    assert main.run(args) == 0
    published_all = json.loads(
        (output / "jobs_all_raw.json").read_text(encoding="utf-8")
    )
    assert [job["id"] for job in published_all] == ["target", "intern"]


def test_output_directory_rejects_a_second_writer(tmp_path):
    output = tmp_path / "output"

    with main._exclusive_output_run(output):
        with pytest.raises(RuntimeError, match="已有任务"):
            with main._exclusive_output_run(output):
                pass


def test_output_directory_waits_for_current_writer(tmp_path):
    output = tmp_path / "output"
    locked = threading.Event()

    def hold_lock():
        with main._exclusive_output_run(output):
            locked.set()
            time.sleep(0.15)

    thread = threading.Thread(target=hold_lock)
    thread.start()
    assert locked.wait(timeout=2)
    started = time.monotonic()
    with main._exclusive_output_run(output, wait_timeout=2):
        elapsed = time.monotonic() - started
    thread.join(timeout=2)

    assert elapsed >= 0.1
    assert not thread.is_alive()


def test_analyze_only_in_same_output_keeps_existing_all_jobs(tmp_path):
    output = tmp_path / "output"
    output.mkdir()
    target = {
        "id": "target",
        "title": "2027届校园招聘-系统工程师",
        "description": "系统集成",
        "requirement": "本科及以上",
        "cities": ["上海"],
        "job_function": "系统工程",
        "job_function_parent": "",
        "required_degree_code": 1,
        "source_url": "https://jobs.example.test/target",
    }
    other = {**target, "id": "other", "title": "社会招聘-系统工程师"}
    _write_json(output / "jobs_raw.json", [target])
    _write_json(output / "jobs_all_raw.json", [target, other])
    _write_json(
        output / "crawl_summary.json",
        {
            "source": {
                "kind": "generic",
                "host": "jobs.example.test",
                "company": "示例公司",
            },
            "server_count": 2,
            "actual_count": 2,
            "unique_count": 2,
            "failed_pages": [],
        },
    )
    args = main.build_parser().parse_args(
        [
            "--input",
            str(output / "jobs_raw.json"),
            "--analyze-only",
            "--output-dir",
            str(output),
        ]
    )

    assert main.run(args) == 0
    published_all = json.loads(
        (output / "jobs_all_raw.json").read_text(encoding="utf-8")
    )
    assert [job["id"] for job in published_all] == ["target", "other"]


def test_analyze_only_full_collection_recomputes_stale_campus_counts(tmp_path):
    source = tmp_path / "source"
    output = tmp_path / "output"
    source.mkdir()
    jobs = [
        {
            "id": "campus",
            "title": "软件测试工程师(J11699)",
            "description": "执行软件测试并跟进缺陷闭环",
            "requirement": "本科及以上学历",
            "_source_scope": "campus",
            "recruit_type": "校园招聘",
        },
        {
            "id": "social",
            "title": "资深销售经理",
            "_source_scope": "social",
            "recruit_type": "社会招聘",
        },
    ]
    _write_json(source / "jobs_all_raw.json", jobs)
    _write_json(
        source / "crawl_summary.json",
        {
            "source": {
                "kind": "beisen",
                "host": "jobs.example.test",
                "company": "示例公司",
            },
            "server_count": 2,
            "actual_count": 2,
            "unique_count": 2,
            "campus_target_count": 1,
            "campus_excluded_count": 2,
            "campus_internship_excluded_count": 1,
            "failed_pages": [],
        },
    )
    args = main.build_parser().parse_args(
        [
            "--input",
            str(source / "jobs_all_raw.json"),
            "--analyze-only",
            "--output-dir",
            str(output),
        ]
    )

    assert main.run(args) == 0

    summary = json.loads((output / "crawl_summary.json").read_text(encoding="utf-8"))
    assert summary["campus_target_count"] == 1
    assert summary["campus_excluded_count"] == 1
    assert summary["campus_internship_excluded_count"] == 0
    assert summary["campus_year_uncertain_count"] == 1
