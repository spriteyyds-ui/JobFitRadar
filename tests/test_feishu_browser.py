from types import SimpleNamespace

from crawler.feishu_browser import FeishuBrowserSession


def _response(url: str, method: str = "POST") -> SimpleNamespace:
    return SimpleNamespace(
        url=url,
        request=SimpleNamespace(method=method),
    )


def test_browser_captures_standard_and_shared_job_responses():
    endpoints = (
        "https://jobs.example/api/v1/search/job/posts",
        "https://jobs.example/api/v1/referral/sharing/search",
        "https://jobs.example/api/v1/portal/sharing/search",
    )

    assert all(
        FeishuBrowserSession._is_job_response(_response(url))
        for url in endpoints
    )


def test_browser_ignores_non_post_and_unrelated_responses():
    assert not FeishuBrowserSession._is_job_response(
        _response(
            "https://jobs.example/api/v1/referral/sharing/search",
            method="GET",
        )
    )
    assert not FeishuBrowserSession._is_job_response(
        _response("https://jobs.example/api/v1/config/job/filters")
    )
