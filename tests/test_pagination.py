from pathlib import Path

from crawler.feishu_api import TransientRequestError, crawl_paginated
from crawler.url_parser import parse_recruitment_url


def _config():
    return parse_recruitment_url(
        "https://nio.jobs.feishu.cn/referral/campus/position?project=123456"
    )


def _payload(ids, count):
    return {
        "code": 0,
        "data": {
            "count": count,
            "job_post_list": [{"id": str(job_id), "title": f"岗位{job_id}"} for job_id in ids],
        },
        "message": "ok",
    }


def test_count_controls_pagination_stop(tmp_path: Path):
    offsets = []

    def fetch(limit, offset):
        offsets.append(offset)
        ids = range(offset, min(offset + limit, 25))
        return _payload(ids, 25)

    result = crawl_paginated(
        config=_config(),
        fetch_page=fetch,
        raw_pages_dir=tmp_path,
        limit=10,
        sleep=lambda _: None,
        random_uniform=lambda _a, _b: 0,
    )
    assert offsets == [0, 10, 20]
    assert result.server_count == 25
    assert result.unique_count == 25
    assert result.complete
    assert len(list(tmp_path.glob("page_*.json"))) == 3


def test_repeated_first_page_is_detected(tmp_path: Path):
    def fetch(_limit, _offset):
        return _payload(range(10), 20)

    result = crawl_paginated(
        config=_config(),
        fetch_page=fetch,
        raw_pages_dir=tmp_path,
        limit=10,
        sleep=lambda _: None,
        random_uniform=lambda _a, _b: 0,
    )
    assert result.failed_pages == [2]
    assert "岗位 ID 完全相同" in result.errors[0]
    assert not result.complete


def test_resume_starts_after_last_saved_page(tmp_path: Path):
    attempts = []

    def interrupted_fetch(limit, offset):
        attempts.append(offset)
        if offset == 0:
            return _payload(range(limit), 15)
        raise TransientRequestError("fixture network interruption")

    first = crawl_paginated(
        config=_config(),
        fetch_page=interrupted_fetch,
        raw_pages_dir=tmp_path,
        limit=10,
        sleep=lambda _: None,
        random_uniform=lambda _a, _b: 0,
    )
    assert first.failed_pages == [2]
    assert (tmp_path / "page_0001.json").exists()

    resumed_offsets = []

    def resumed_fetch(limit, offset):
        resumed_offsets.append(offset)
        return _payload(range(offset, 15), 15)

    second = crawl_paginated(
        config=_config(),
        fetch_page=resumed_fetch,
        raw_pages_dir=tmp_path,
        limit=10,
        sleep=lambda _: None,
        random_uniform=lambda _a, _b: 0,
    )
    assert resumed_offsets == [10]
    assert second.resumed_pages == 1
    assert second.unique_count == 15
    assert second.complete


def test_failed_first_page_does_not_claim_zero_server_jobs(tmp_path: Path):
    def fetch(_limit, _offset):
        raise TransientRequestError("fixture network interruption")

    result = crawl_paginated(
        config=_config(),
        fetch_page=fetch,
        raw_pages_dir=tmp_path,
        limit=10,
        sleep=lambda _: None,
        random_uniform=lambda _a, _b: 0,
    )
    assert result.server_count is None
    assert result.missing_count is None
    assert result.failed_pages == [1]
    assert not result.complete
