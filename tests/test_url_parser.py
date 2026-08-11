from crawler.security import REDACTED, sanitize_url
from crawler.feishu_api import FeishuAPIClient
from crawler.url_parser import for_full_crawl, parse_recruitment_url


def test_project_and_referral_portal_are_parsed():
    config = parse_recruitment_url(
        "https://nio.jobs.feishu.cn/referral/campus/position"
        "?keywords=&project=7660736309090715940&current=1&limit=10"
        "&token=fixture-token"
    )
    assert config.host == "nio.jobs.feishu.cn"
    assert config.project_id == "7660736309090715940"
    assert config.website_path == "referral/campus"
    assert config.portal_type == 6
    assert config.portal_channel == "saas-referral"
    assert config.portal_entrance == 1
    assert "fixture-token" not in config.source_url
    assert "input_url=" not in repr(config)


def test_referral_share_uses_sharing_endpoint_without_persisting_token():
    config = parse_recruitment_url(
        "https://li.jobs.feishu.cn/referral/campus/position/share/"
        "?current=1&limit=10&token=fixture-referral-token"
    )

    assert config.is_referral_share
    assert config.api_url.endswith("/api/v1/referral/sharing/search")
    assert config.referral_token == "fixture-referral-token"
    assert "fixture-referral-token" not in config.source_url
    assert "fixture-referral-token" not in repr(config)

    client = FeishuAPIClient(config)
    assert client.request_body(10, 0)["referral_token"] == (
        "fixture-referral-token"
    )
    assert client.request_headers()["Referer"] == config.input_url


def test_url_sanitization_redacts_all_sensitive_parameter_names():
    url = (
        "https://example.jobs.feishu.cn/referral/campus/position?project=123"
        "&token=t1&_signature=s1&access_token=a1&csrf=c1"
        "&session=x1&cookie=y1"
    )
    sanitized = sanitize_url(url)
    for secret in ("t1", "s1", "a1", "c1", "x1", "y1"):
        assert secret not in sanitized
    assert sanitized.count("%5BREDACTED%5D") == 6
    assert REDACTED not in url


def test_numeric_tenant_path_and_category_work_without_project():
    config = parse_recruitment_url(
        "https://agirobot.jobs.feishu.cn/302677/position/list"
        "?keywords=&category=6937213309162752293&project="
        "&current=1&limit=10&functionCategory="
        "&share_token=fixture-share-token"
    )
    assert config.host == "agirobot.jobs.feishu.cn"
    assert config.project_id == ""
    assert config.category_ids == ("6937213309162752293",)
    assert config.website_path == "302677"
    assert config.portal_type == 2
    assert config.portal_channel == "saas-career"
    assert "fixture-share-token" not in config.source_url

    body = FeishuAPIClient(config).request_body(limit=10, offset=0)
    assert body["job_category_id_list"] == ["6937213309162752293"]
    assert body["subject_id_list"] == []

    full = for_full_crawl(config)
    full_body = FeishuAPIClient(full).request_body(limit=10, offset=0)
    assert full.category_ids == ()
    assert full_body["job_category_id_list"] == []
    assert full_body["subject_id_list"] == []
    assert "category=" not in full.input_url
    assert "fixture-share-token" in full.input_url
    assert "fixture-share-token" not in full.source_url


def test_full_crawl_keeps_project_as_recruitment_scope():
    config = parse_recruitment_url(
        "https://nio.jobs.feishu.cn/referral/campus/position"
        "?project=7660736309090715940&keywords=control&location=310000"
    )
    full = for_full_crawl(config)
    body = FeishuAPIClient(full).request_body(limit=10, offset=0)
    assert body["subject_id_list"] == ["7660736309090715940"]
    assert body["location_code_list"] == []
    assert body["keyword"] == ""
