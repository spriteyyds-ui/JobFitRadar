import json
from pathlib import Path

from matcher.scorer import rank_jobs, score_job

ROOT = Path(__file__).resolve().parents[1]
PROFILE = json.loads(
    (ROOT / "config" / "user_profile.example.json").read_text(encoding="utf-8")
)
RULES = json.loads((ROOT / "config" / "scoring_rules.json").read_text(encoding="utf-8"))


def _job(title, description, requirement, function=""):
    return {
        "id": title,
        "title": title,
        "description": description,
        "requirement": requirement,
        "cities": ["上海"],
        "job_function": function,
        "job_function_parent": "",
        "required_degree_code": 2,
    }


def test_technical_project_management_beats_business_operation():
    technical = _job(
        "软件技术项目经理",
        "负责软件需求管理、开发计划、问题闭环、软件交付和跨团队协调。",
        "本科及以上，熟悉 Jira，有汽车软件研发项目经验者优先。",
        "技术项目管理",
    )
    operation = _job(
        "营销域AI产品运营",
        "负责市场营销、活动运营、用户增长和销售运营。",
        "本科及以上，有门店运营经验者优先。",
        "产品运营",
    )
    technical_score = score_job(technical, PROFILE, RULES)
    operation_score = score_job(operation, PROFILE, RULES)
    assert technical_score["total_score"] > operation_score["total_score"] + 20
    assert technical_score["direction_score"] >= 28
    assert any("技术项目管理" in point for point in technical_score["matched_points"])
    assert "不建议" in operation_score["recommendation"] or operation_score["total_score"] < 60


def test_system_integration_beats_pure_llm_research():
    system = _job(
        "智能驾驶系统集成与验证工程师",
        "负责智能驾驶系统集成、功能验证、CAN数据分析、问题定位和闭环。",
        "熟悉 C++、Python、Linux，硕士优先。",
        "智能驾驶",
    )
    llm = _job(
        "端到端大模型算法工程师",
        "负责世界模型、强化学习和大规模分布式训练。",
        "必须有顶会论文、端到端量产和强化学习经验，博士及以上。",
        "算法",
    )
    system_score = score_job(system, PROFILE, RULES)
    llm_score = score_job(llm, PROFILE, RULES)
    assert system_score["total_score"] > llm_score["total_score"]
    assert llm_score["hard_risks"]
    assert system_score["direction_score"] > llm_score["direction_score"]


def test_ranker_keeps_same_title_with_different_ids():
    jobs = [
        {**_job("软件测试工程师", "功能验证", "本科及以上"), "id": "a"},
        {**_job("软件测试工程师", "系统集成", "本科及以上"), "id": "b"},
    ]
    ranked = rank_jobs(jobs, PROFILE, RULES)
    assert {job["id"] for job in ranked} == {"a", "b"}


def test_nested_personal_profile_affects_skills_without_inventing_location_preference():
    first_city = _job(
        "智能驾驶数据分析工程师",
        "负责实车问题分析，使用 mviz 对数据进行可视化复盘。",
        "本科及以上。",
        "智能驾驶",
    )
    other_city = {**first_city, "id": "other-city", "cities": ["成都"]}

    first_score = score_job(first_city, PROFILE, RULES)
    other_score = score_job(other_city, PROFILE, RULES)

    assert any("mviz" in point for point in first_score["matched_points"])
    assert PROFILE["career_goal"]["preferred_locations"] == []
    assert first_score["career_value_score"] == other_score["career_value_score"]


def test_short_ascii_skills_do_not_match_inside_english_words():
    unrelated = _job(
        "Search Infrastructure Researcher",
        (
            "Candidates will build rapidly scalable systems while collaborating "
            "on resilient and possible research directions."
        ),
        "Strong communication skills and research experience are preferred.",
        "Research",
    )

    scored = score_job(unrelated, PROFILE, RULES)
    evidence = "；".join(scored["matched_points"])

    for false_positive in ("CAN", "PID", "HIL", "SIL"):
        assert false_positive not in evidence
    assert scored["skill_score"] == 0


def test_short_ascii_skills_still_match_real_tokens():
    control = _job(
        "车辆控制测试工程师",
        "负责 CAN 数据分析、PID 控制器标定以及 HIL/SIL 测试。",
        "熟悉 C++ 与 Linux，本科及以上。",
        "车辆控制",
    )

    scored = score_job(control, PROFILE, RULES)
    evidence = "；".join(scored["matched_points"])

    for expected in ("CAN", "PID", "HIL", "SIL"):
        assert expected in evidence


def test_public_profile_template_is_sanitized_and_has_required_fields():
    education = PROFILE["education"]

    assert PROFILE["profile_version"] == "1.0"
    assert education["graduation_year"] == 2027
    assert education["graduate_school"] == "示例大学"
    assert PROFILE["career_goal"]["primary_target_role"]
    assert PROFILE["career_goal"]["preferred_locations"] == []
    assert PROFILE["technical_skills"]["strong"]
    assert "graduate_gpa" not in education
    assert "current_experience" not in PROFILE


def test_system_quality_role_beats_manual_road_test_execution():
    quality = _job(
        "智能辅助驾驶质量工程师",
        "负责NOA系统验证、实车集成、执行器联调、问题闭环和自动化测试开发。",
        "控制、自动化或车辆相关专业本科及以上，熟悉CAN和Python。",
        "智能辅助驾驶质量",
    )
    manual = _job(
        "道路测试员",
        "按照固定路线执行重复测试用例并记录现象。",
        "本科及以上，能够长期出差。",
        "纯人工道路测试",
    )

    quality_score = score_job(quality, PROFILE, RULES)
    manual_score = score_job(manual, PROFILE, RULES)

    assert quality_score["total_score"] > manual_score["total_score"] + 25
    assert quality_score["direction_score"] >= 26
    assert manual_score["direction_score"] <= 6


def test_specialist_bonus_is_not_misclassified_as_hard_requirement():
    bonus = _job(
        "智能测试工具链研发工程师",
        "负责自动化测试、测试工具链和车辆日志分析。",
        "本科及以上，有TensorRT或CUDA经验者优先。",
        "测试开发",
    )
    required = {
        **bonus,
        "id": "required",
        "requirement": "本科及以上，必须具备TensorRT底层优化经验。",
    }

    bonus_score = score_job(bonus, PROFILE, RULES)
    required_score = score_job(required, PROFILE, RULES)

    assert not bonus_score["hard_risks"]
    assert any("加分项" in gap for gap in bonus_score["gaps"])
    assert any("TensorRT" in risk for risk in required_score["hard_risks"])
    assert bonus_score["hard_requirement_score"] > required_score["hard_requirement_score"]


def test_technical_pm_high_score_conditions_are_recognized():
    technical_pm = _job(
        "智能车控软件技术项目经理",
        (
            "理解工程内容但不要求亲自完成全部开发；负责定位Bug归属并组织多团队解决；"
            "将功能定义落地为开发计划和交付任务；跟踪开发状态、版本管理、风险识别、"
            "软件联调和实车回归。"
        ),
        "控制、自动化、车辆或软件相关专业本科及以上，具备跨部门协调能力。",
        "软件技术项目管理",
    )

    scored = score_job(technical_pm, PROFILE, RULES)

    assert scored["direction_score"] == 30
    assert scored["career_value_score"] == 10
    assert any("软件技术项目管理匹配" in point for point in scored["matched_points"])
    assert scored["total_score"] >= 85


def test_delivery_responsibilities_score_without_project_manager_title():
    delivery = _job(
        "智能辅助驾驶软件交付工程师",
        (
            "负责需求评审、问题管理和Bug归属判断，协调算法、执行器与测试团队；"
            "跟踪开发状态和版本交付，维护风险清单，并通过实车回归完成偏差闭环。"
        ),
        "本科及以上，理解车辆软件模块接口、系统状态与功能定义。",
        "软件交付",
    )

    scored = score_job(delivery, PROFILE, RULES)

    assert scored["direction_score"] == 30
    assert any("软件技术项目管理匹配" in point for point in scored["matched_points"])
    assert scored["experience_score"] >= 16


def test_administrative_project_management_does_not_receive_technical_pm_boost():
    administrative = _job(
        "行政项目经理",
        "负责会议安排、材料归档、流程申请、进度汇报和日常行政协调。",
        "本科及以上，沟通能力良好。",
        "行政项目管理",
    )

    scored = score_job(administrative, PROFILE, RULES)

    assert scored["direction_score"] <= 6
    assert scored["career_value_score"] == 0
