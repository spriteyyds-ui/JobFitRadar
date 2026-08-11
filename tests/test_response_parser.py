import json
from pathlib import Path

import pytest

from crawler.response_parser import (
    ResponseParseError,
    deduplicate_by_id,
    parse_job_response,
)


def test_interface_response_is_parsed():
    path = Path(__file__).parent / "fixtures" / "feishu_page_1.json"
    parsed = parse_job_response(json.loads(path.read_text(encoding="utf-8")))
    assert parsed.count == 2
    assert parsed.ids == ["job-001", "job-002"]


def test_only_job_id_is_used_for_deduplication():
    posts = [
        {"id": "1", "title": "同名岗位"},
        {"id": "1", "title": "名称发生变化"},
        {"id": "2", "title": "同名岗位"},
    ]
    assert [post["id"] for post in deduplicate_by_id(posts)] == ["1", "2"]


def test_interface_shape_change_is_rejected():
    with pytest.raises(ResponseParseError):
        parse_job_response({"code": 0, "data": {"job_post_list": "not-a-list"}})
