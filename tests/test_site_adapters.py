import logging

from crawler.campus_filter import filter_campus_year
from crawler.site_adapters import (
    company_from_page_title,
    PageData,
    _baidu_page,
    _crawl_pages,
    _inovance_page,
    _oppo_page,
    _pdd_page,
    crawl_source,
)
from crawler.source_router import detect_source


def test_oppo_response_mapping(monkeypatch):
    monkeypatch.setattr(
        "crawler.site_adapters._post_json",
        lambda *args, **kwargs: {
            "code": 0,
            "data": {
                "total": 1,
                "records": [{"idProjPosition": "oppo-1", "positionName": "控制"}],
            },
        },
    )
    page = _oppo_page(
        detect_source("https://careers.oppo.com/university/oppo/campus/post"),
        1,
        100,
    )
    assert page.count == 1
    assert page.jobs[0]["id"] == "oppo-1"


def test_company_name_is_cleaned_from_public_page_title():
    assert company_from_page_title("58同城 - 校园招聘", "58") == "58同城"
    assert company_from_page_title("360集团校园招聘", "360campus") == "360集团"


def test_inovance_and_pdd_response_mapping(monkeypatch):
    responses = iter(
        [
            {
                "code": 200,
                "data": {
                    "total": 1,
                    "records": [{"adId": "ino-1", "adJobName": "【27校招】控制"}],
                },
            },
            {
                "success": True,
                "result": {
                    "total": "1",
                    "list": [{"id": "pdd-1", "graduationYear": "2027"}],
                },
            },
        ]
    )
    monkeypatch.setattr(
        "crawler.site_adapters._post_json",
        lambda *args, **kwargs: next(responses),
    )
    inovance = _inovance_page(
        detect_source("https://recruit.inovance.com/#/campus/jobs"), 1, 100
    )
    pdd = _pdd_page(
        detect_source("https://careers.pddglobalhr.com/campus/grad"), 1, 100
    )
    assert inovance.jobs[0]["id"] == "ino-1"
    assert pdd.jobs[0]["id"] == "pdd-1"


def test_baidu_graduate_response_mapping(monkeypatch):
    captured = {}

    def fake_request(form, retries=1):
        captured.update(form)
        return {
            "status": "ok",
            "data": {
                "total": "1",
                "list": [
                    {
                        "postId": "baidu-1",
                        "name": "北京-2027届系统工程师",
                        "workContent": "系统集成",
                        "serviceCondition": "本科及以上",
                        "workPlace": "北京市",
                        "postType": "技术",
                        "projectType": "校招",
                    }
                ],
            },
        }

    monkeypatch.setattr(
        "parsers.baidu._request_page",
        fake_request,
    )
    page = _baidu_page(
        detect_source(
            "https://talent.baidu.com/jobs/list?recruitType=GRADUATE"
        ),
        1,
        10,
    )
    assert page.count == 1
    assert page.jobs[0]["id"] == "baidu-1"
    assert page.jobs[0]["recruit_type"] == "校园招聘"
    assert captured["projectType"] == ""


def test_moka_fragment_campus_scope_is_applied_to_all_jobs(monkeypatch, tmp_path):
    spec = detect_source(
        "https://app.mokahr.com/recommendation-apply/deeproute/6488"
        "?sharePageId=4200484#/jobs/?isCampusJob=1"
    )
    monkeypatch.setattr(
        "crawler.site_adapters._fetch_hiring_radar",
        lambda _spec: (
            [
                {"id": "formal", "title": "感知算法工程师"},
                {"id": "intern", "title": "软件实习生"},
                {"id": "old", "title": "2026届系统工程师"},
            ],
            "moka",
        ),
    )
    monkeypatch.setattr(
        "crawler.site_adapters._detect_public_page_company",
        lambda _spec: "元戎启行",
    )

    result = crawl_source(spec, tmp_path, logger=logging.getLogger("test"))
    assert {job["_source_scope"] for job in result.raw_jobs} == {"校园招聘"}

    filtered = filter_campus_year(result.raw_jobs, 2027)
    assert [job["id"] for job in filtered.jobs] == ["formal"]
    assert filtered.internship_excluded_count == 1


def test_external_adapter_resume_and_repeat_detection(tmp_path):
    spec = detect_source("https://careers.oppo.com/university/oppo/campus/post")

    def payload(page: int) -> dict:
        ids = ["a", "b"] if page == 1 else ["c"]
        return {
            "code": 0,
            "data": {
                "total": 3,
                "records": [
                    {"idProjPosition": job_id, "positionName": job_id}
                    for job_id in ids
                ],
            },
        }

    calls: list[int] = []

    def fetch(page: int, size: int) -> PageData:
        calls.append(page)
        raw = payload(page)
        records = [
            {**item, "id": item["idProjPosition"]}
            for item in raw["data"]["records"]
        ]
        return PageData(records, 3, raw)

    def parse(raw: dict) -> PageData:
        records = [
            {**item, "id": item["idProjPosition"]}
            for item in raw["data"]["records"]
        ]
        return PageData(records, 3, raw)

    first = _crawl_pages(
        spec,
        tmp_path,
        fetch,
        parse,
        page_size=100,
        logger=logging.getLogger("test"),
        sleep=lambda _: None,
    )
    assert first.complete
    assert calls == [1, 2]

    calls.clear()
    resumed = _crawl_pages(
        spec,
        tmp_path,
        fetch,
        parse,
        page_size=100,
        logger=logging.getLogger("test"),
        sleep=lambda _: None,
    )
    assert resumed.complete
    assert resumed.resumed_pages == 2
    assert calls == []

    repeated_dir = tmp_path / "repeated"

    def repeat_fetch(page: int, size: int) -> PageData:
        jobs = [{"id": "same"}]
        return PageData(jobs, 2, {"page": page})

    repeated = _crawl_pages(
        spec,
        repeated_dir,
        repeat_fetch,
        lambda raw: PageData([], 0, raw),
        page_size=100,
        logger=logging.getLogger("test"),
        sleep=lambda _: None,
    )
    assert not repeated.complete
    assert repeated.failed_pages == [2]
    assert "完全相同" in repeated.errors[0]
