from crawler.normalizer import clean_job_text, normalize_jobs
from crawler.url_parser import parse_recruitment_url


def test_normalizer_preserves_lines_and_prefers_city_list():
    config = parse_recruitment_url(
        "https://nio.jobs.feishu.cn/referral/campus/position?project=123456"
    )
    raw = {
        "id": "1",
        "title": "  系统&nbsp;工程师 ",
        "description": "职责一<br>职责二",
        "requirement": "C++  熟练\n\n\nPython",
        "city_list": [{"name": "上海"}],
        "job_post_info": {
            "address_list": [{"name": "不应作为城市的服务中心"}],
            "required_degree": {"code": 2},
        },
    }
    normalized = normalize_jobs([raw], config, {"1": 3})[0]
    assert normalized["title"] == "系统 工程师"
    assert normalized["description"] == "职责一\n职责二"
    assert normalized["requirement"] == "C++ 熟练\n\nPython"
    assert normalized["cities"] == ["上海"]
    assert normalized["source_page"] == 3
    assert "token" not in normalized["source_url"]


def test_clean_text_decodes_entities_without_rewriting_keywords():
    assert clean_job_text("ROS2&nbsp;&amp;&nbsp;C++") == "ROS2 & C++"


def test_feishu_job_category_falls_back_to_job_function():
    config = parse_recruitment_url(
        "https://example.jobs.feishu.cn/302677/position/list"
    )
    normalized = normalize_jobs(
        [
            {
                "id": "category-1",
                "title": "控制工程师",
                "job_category": {
                    "name": "智能制造",
                    "parent": {"name": "技术"},
                },
            }
        ],
        config,
    )
    assert normalized[0]["job_function"] == "智能制造"
    assert normalized[0]["job_function_parent"] == "技术"
