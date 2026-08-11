import base64
import json

from Crypto.Cipher import AES
from Crypto.Util.Padding import pad

from crawler.generic_browser import (
    CapturedJSON,
    _load_generic_resume,
    _navigation_failure_message,
    advance_captured_request,
    captured_page_size,
    extract_job_page,
    inferred_terminal_count,
    infer_company_name,
    is_job_detail_url,
    is_public_json_candidate,
    resume_page_url,
)
from crawler.source_router import SourceSpec
from parsers.moka import IV


def test_generic_json_extractor_finds_nested_job_list_and_count():
    jobs, count = extract_job_page(
        {
            "code": 0,
            "data": {
                "totalCount": 2,
                "records": [
                    {
                        "positionId": "a",
                        "positionName": "2027届控制工程师",
                        "jobDescription": "车辆控制",
                        "jobRequirement": "C++",
                        "workLocation": "上海",
                    },
                    {
                        "positionId": "b",
                        "positionName": "2027届系统工程师",
                        "jobDescription": "系统集成",
                        "jobRequirement": "Python",
                        "workLocation": "北京",
                    },
                ],
            },
        }
    )
    assert count == 2
    assert [job["id"] for job in jobs] == ["a", "b"]
    assert jobs[0]["description"] == "车辆控制"


def test_generic_browser_explains_local_network_permission_failure():
    message = _navigation_failure_message(
        "Page.goto: net::ERR_NETWORK_ACCESS_DENIED"
    )
    assert "没有外网访问权限" in message
    assert "重新启动" in message


def test_generic_json_extractor_ignores_filter_option_lists():
    jobs, count = extract_job_page(
        {
            "cities": [{"name": "上海"}, {"name": "北京"}],
            "jobs": [
                {
                    "jobId": "job-1",
                    "jobTitle": "2027届机器人软件工程师",
                    "responsibilities": "开发ROS2系统",
                }
            ],
        }
    )
    assert count == 0
    assert [job["id"] for job in jobs] == ["job-1"]


def test_generic_json_extractor_rejects_cms_marketing_cards():
    jobs, count = extract_job_page(
        {
            "data": [
                {
                    "title": "关注人才成长",
                    "description": "关注校招生长期发展，提供培训和员工活动。",
                    "url": "http://",
                },
                {
                    "title": "舒适的办公环境",
                    "description": "免费食堂、健身房和空中花园。",
                },
            ]
        }
    )
    assert jobs == []
    assert count == 0


def test_generic_json_extractor_rejects_encoded_project_cards():
    jobs, count = extract_job_page(
        {
            "Data": [
                {
                    "Title": "&amp;lt;p&amp;gt;算法岗位快速通道&amp;lt;/p&amp;gt;",
                    "Description": "面向校园人才的招聘专项",
                    "Url": "/campus/jobs",
                }
            ]
        }
    )
    assert jobs == []
    assert count == 0


def test_generic_json_extractor_supports_oppo_position_fields():
    jobs, count = extract_job_page(
        {
            "code": 0,
            "data": {
                "total": 141,
                "records": [
                    {
                        "idProjPosition": "oppo-1",
                        "positionName": "2027届系统集成工程师",
                        "positionDesc": "负责智能驾驶系统集成",
                        "positionRequire": "熟悉 C++ 和 Linux",
                        "workCityName": "深圳",
                    }
                ],
            },
        }
    )
    assert count == 141
    assert jobs[0]["id"] == "oppo-1"
    assert jobs[0]["description"] == "负责智能驾驶系统集成"


def test_generic_json_extractor_decrypts_public_moka_envelope():
    payload = {
        "data": {
            "total": 1,
            "jobs": [
                {
                    "id": "moka-1",
                    "title": "2027届飞控工程师",
                    "jobDescription": "负责飞行控制系统开发",
                    "jobRequirement": "熟悉 C++",
                    "locations": [{"cityName": "深圳市"}],
                    "zhineng": {"name": "飞控算法"},
                    "projectFolder": {
                        "name": "DJI 大疆 2027 “拓疆者”校园招聘"
                    },
                }
            ],
        }
    }
    key = b"fixture-key-1234"
    encrypted = AES.new(key, AES.MODE_CBC, IV).encrypt(
        pad(json.dumps(payload).encode("utf-8"), 16)
    )
    jobs, count = extract_job_page(
        {
            "data": base64.b64encode(encrypted).decode("ascii"),
            "necromancer": key.decode("ascii"),
        }
    )
    assert count == 1
    assert jobs[0]["id"] == "moka-1"
    assert jobs[0]["location"] == "深圳市"
    assert jobs[0]["dept"] == "飞控算法"
    assert jobs[0]["projectName"] == "DJI 大疆 2027 “拓疆者”校园招聘"
    assert jobs[0]["recruit_type"] == "校园招聘"


def test_generic_replay_advances_json_page_without_exposing_request():
    capture = CapturedJSON(
        payload={},
        method="POST",
        headers={
            "content-type": "application/json",
            "referer": "https://careers.example/jobs?share_token=fake-secret",
        },
        url="https://careers.example/api/jobs?share_token=fake-secret",
        post_data=json.dumps({"pageNum": 1, "pageSize": 20, "keyword": ""}),
    )
    advanced = advance_captured_request(capture, observed_page_size=10)
    assert advanced is not None
    next_url, next_body = advanced
    assert next_url == capture.url
    assert json.loads(next_body or "{}")["pageNum"] == 2
    assert "fake-secret" not in repr(capture)


def test_generic_replay_advances_offset_and_query_page():
    offset_capture = CapturedJSON(
        payload={},
        method="POST",
        headers={"content-type": "application/x-www-form-urlencoded"},
        url="https://jobs.example/api/list",
        post_data="offset=10&limit=10&keyword=",
    )
    offset_advanced = advance_captured_request(
        offset_capture,
        observed_page_size=10,
    )
    assert offset_advanced is not None
    assert "offset=20" in (offset_advanced[1] or "")

    query_capture = CapturedJSON(
        payload={},
        method="GET",
        headers={},
        url="https://jobs.example/api/list?page=3&pageSize=25",
    )
    query_advanced = advance_captured_request(
        query_capture,
        observed_page_size=25,
    )
    assert query_advanced is not None
    assert "page=4" in query_advanced[0]


def test_generic_unknown_count_continues_until_short_page():
    capture = CapturedJSON(
        payload={},
        method="POST",
        headers={"content-type": "application/json"},
        url="https://jobs.example/api/jobs",
        post_data=json.dumps({"offset": 0, "limit": 30}),
    )
    jobs, count = extract_job_page(
        {
            "data": {
                "jobStats": {"total": 0},
                "jobs": [
                    {
                        "jobId": f"job-{index}",
                        "jobTitle": f"控制工程师 {index}",
                        "responsibilities": "控制系统开发",
                    }
                    for index in range(30)
                ],
            }
        }
    )
    assert len(jobs) == 30
    assert count == 0
    assert captured_page_size(capture) == 30
    assert (
        inferred_terminal_count(
            server_count=None,
            capture=capture,
            page_length=30,
            unique_count=30,
        )
        is None
    )
    assert (
        inferred_terminal_count(
            server_count=None,
            capture=capture,
            page_length=18,
            unique_count=138,
        )
        == 138
    )


def test_public_json_candidate_accepts_text_xhr_but_rejects_assets():
    assert is_public_json_candidate(
        status=200,
        resource_type="xhr",
        content_length=None,
    )
    assert not is_public_json_candidate(
        status=200,
        resource_type="script",
        content_length="1000",
    )
    assert not is_public_json_candidate(
        status=200,
        resource_type="fetch",
        content_length=str(6 * 1024 * 1024),
    )


def test_resume_page_url_only_updates_existing_page_parameter():
    assert (
        resume_page_url(
            "https://jobs.example/campus?current=1&limit=100",
            10,
        )
        == "https://jobs.example/campus?current=10&limit=100"
    )
    assert resume_page_url("https://jobs.example/campus", 10) is None


def test_job_detail_url_detection_rejects_list_pages():
    assert is_job_detail_url("https://jobs.example/campus/jobs/abc-123")
    assert is_job_detail_url(
        "https://jobs.example/position/view?positionId=abc-123"
    )
    assert not is_job_detail_url("https://jobs.example/campus/jobs")
    assert not is_job_detail_url("https://jobs.example/position/list?page=2")


def test_company_name_is_inferred_from_recruitment_page_title():
    assert infer_company_name("CVTE校园招聘", "campus") == "CVTE"
    assert infer_company_name("字节跳动校园招聘 | 职位", "jobs") == "字节跳动"


def test_generic_resume_loads_contiguous_saved_pages(tmp_path):
    spec = SourceSpec(
        "generic",
        "jobs.example",
        "示例公司",
        "https://jobs.example/campus?current=1&limit=10",
        "https://jobs.example/campus?current=1&limit=10",
    )
    for page, job_id in ((1, "job-1"), (2, "job-2")):
        payload = {
            "_crawler": {
                "kind": "generic",
                "host": "jobs.example",
                "page": page,
            },
            "response": {
                "count": 2,
                "jobs": [{"id": job_id, "title": f"岗位 {page}"}],
            },
        }
        (tmp_path / f"page_{page:04d}.json").write_text(
            json.dumps(payload, ensure_ascii=False),
            encoding="utf-8",
        )

    unique, pages, previous, count, page_count = _load_generic_resume(
        tmp_path,
        spec,
    )
    assert list(unique) == ["job-1", "job-2"]
    assert pages == {"job-1": 1, "job-2": 2}
    assert previous == ["job-2"]
    assert count == 2
    assert page_count == 2


def test_generic_resume_does_not_trust_legacy_page_length_as_total(tmp_path):
    spec = SourceSpec(
        "generic",
        "jobs.example",
        "示例公司",
        "https://jobs.example/campus",
        "https://jobs.example/campus",
    )
    payload = {
        "_crawler": {
            "kind": "generic",
            "host": "jobs.example",
            "page": 1,
            "page_size": 30,
        },
        "response": {
            "count": 30,
            "jobs": [
                {"id": f"job-{index}", "title": f"岗位 {index}"}
                for index in range(30)
            ],
        },
    }
    (tmp_path / "page_0001.json").write_text(
        json.dumps(payload, ensure_ascii=False),
        encoding="utf-8",
    )

    unique, _, _, count, page_count = _load_generic_resume(tmp_path, spec)
    assert len(unique) == 30
    assert count is None
    assert page_count == 1
