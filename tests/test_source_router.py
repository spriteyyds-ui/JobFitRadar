import pytest

from crawler.source_router import detect_source


@pytest.mark.parametrize(
    ("url", "kind"),
    [
        ("https://careers.oppo.com/university/oppo/campus/post", "oppo"),
        ("https://recruit.inovance.com/#/campus/jobs", "inovance"),
        ("https://careers.pddglobalhr.com/campus/grad?t=fake-code", "pdd"),
        (
            "https://agirobot.jobs.feishu.cn/302677/position/list"
            "?share_token=fake-token",
            "feishu",
        ),
        ("https://xiaopeng.jobs.feishu.cn/campus/position/list", "feishu"),
        ("https://jobs.ashbyhq.com/example", "ashby"),
        ("https://boards.greenhouse.io/example", "greenhouse"),
        ("https://jobs.lever.co/example", "lever"),
        (
            "https://example.wd5.myworkdayjobs.com/ExampleExternal",
            "workday",
        ),
    ],
)
def test_detect_source(url, kind):
    spec = detect_source(url)
    assert spec.kind == kind
    assert "fake-token" not in spec.source_url
    if "agirobot.jobs.feishu.cn" in url:
        assert spec.company == "智元机器人"
    if "xiaopeng.jobs.feishu.cn" in url:
        assert spec.company == "小鹏汽车"


def test_unknown_https_recruitment_site_uses_generic_browser_route():
    spec = detect_source("https://careers.example-robotics.com/jobs")
    assert spec.kind == "generic"
    assert spec.company == "example-robotics"


def test_moka_campus_and_recommendation_urls_are_recognized():
    campus = detect_source(
        "https://app.mokahr.com/m/campus-recruitment/demo/12345"
        "?recommendCode=fictional#/jobs"
    )
    recommendation = detect_source(
        "https://app.mokahr.com/recommendation-apply/demo2/67890"
        "?recommendCode=fictional#/jobs"
    )
    assert (campus.kind, campus.org_id, campus.site_id) == (
        "moka",
        "demo",
        "12345",
    )
    assert (
        recommendation.kind,
        recommendation.org_id,
        recommendation.site_id,
    ) == ("moka", "demo2", "67890")


def test_moka_custom_domain_is_recognized_from_public_path():
    dji = detect_source(
        "https://apply.careers.dji.com/campus-recruitment/dji/143359"
        "?locale=zh-CN#/"
    )
    assert (dji.kind, dji.org_id, dji.site_id) == ("moka", "dji", "143359")
    assert dji.company == "DJI 大疆"


def test_zyt_custom_domain_is_recognized_as_beisen():
    zyt = detect_source(
        "https://we.zyt.com/5/jobs"
        "?shareId=fictional&shareSource=2"
    )
    assert zyt.kind == "beisen"
    assert zyt.company == "深圳市卓驭科技有限公司"
    assert zyt.portal_id == "bc107655-81f9-4b13-b330-f0f13d5dcd5a"
    assert zyt.jobs_path == "/5/jobs"


def test_http_recruitment_url_is_upgraded_and_toutiao_is_bytedance():
    secure = detect_source("http://career.example.com/jobs")
    bytedance = detect_source(
        "https://job.toutiao.com/campus/m/position"
        "?external_referral_code=fictional"
    )
    assert secure.input_url.startswith("https://")
    assert secure.source_url.startswith("https://")
    assert bytedance.kind == "bytedance"
    assert bytedance.host == "jobs.bytedance.com"
    assert bytedance.input_url.endswith("current=1&limit=100")
    assert "external_referral_code" not in bytedance.input_url
