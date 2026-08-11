from crawler.campus_filter import filter_campus_year


def test_filter_uses_full_job_content_and_structured_year():
    jobs = [
        {
            "id": "pdd-1",
            "name": "控制工程师",
            "graduationYear": "2027",
            "jobDuty": "车辆控制与仿真",
        },
        {
            "id": "inovance-1",
            "adJobName": "控制硬件工程师",
            "jobDescription": "【27校招 - 通用研发】参与控制器开发",
        },
        {
            "id": "oppo-1",
            "positionName": "软件工程师",
            "projectName": "2027届应届生校园招聘",
        },
        {
            "id": "social-1",
            "title": "资深销售经理",
            "recruit_type": "社会招聘",
        },
    ]
    result = filter_campus_year(jobs, 2027)
    assert [job["id"] for job in result.jobs] == [
        "pdd-1",
        "inovance-1",
        "oppo-1",
    ]
    assert result.excluded_count == 1


def test_wrong_year_and_uncertain_campus_are_not_mixed_into_2027():
    result = filter_campus_year(
        [
            {"id": "2026", "title": "2026届校园招聘-控制工程师"},
            {"id": "unknown", "title": "校园招聘-控制工程师"},
        ],
        2027,
    )
    assert [job["id"] for job in result.jobs] == ["unknown"]
    assert result.uncertain_count == 1


def test_wrong_scope_year_is_excluded_unless_body_explicitly_targets_2027():
    result = filter_campus_year(
        [
            {
                "id": "title-2026",
                "title": "2026届校园招聘-控制工程师",
                "requirement": "了解2027款车型控制系统者优先",
            },
            {
                "id": "structured-2026",
                "title": "校园招聘-机器人软件工程师",
                "graduationYear": "2026",
                "description": "参与2027年度软件平台建设",
            },
            {
                "id": "conflict-kept",
                "title": "2026届校园招聘-车辆控制工程师",
                "requirement": "同时面向2027届毕业生开放申请",
            },
            {
                "id": "title-2027",
                "title": "2027届校园招聘-系统集成工程师",
                "requirement": "参与过2026年度项目者优先",
            },
        ],
        2027,
    )
    assert [job["id"] for job in result.jobs] == ["conflict-kept", "title-2027"]
    assert result.year_conflict_count == 1


def test_internships_are_excluded_but_early_batch_and_talent_plan_remain():
    result = filter_campus_year(
        [
            {
                "id": "intern-structured",
                "title": "【27届暑期】控制算法岗位",
                "recruit_type": {
                    "name": "实习",
                    "parent": {"name": "校招"},
                },
            },
            {
                "id": "intern-title",
                "title": "2027届校园招聘-控制算法实习生",
                "recruit_type": "校园招聘",
            },
            {
                "id": "formal",
                "title": "2027届校园招聘-控制算法工程师",
                "recruit_type": {
                    "name": "正式",
                    "parent": {"name": "校招"},
                },
            },
            {
                "id": "early",
                "title": "2027届技术提前批-规划控制工程师",
            },
            {
                "id": "talent",
                "title": "2027届新星人才计划-机器人软件工程师",
                "projectName": "2027届校园招聘",
            },
        ],
        2027,
    )
    assert [job["id"] for job in result.jobs] == ["formal", "early", "talent"]
    assert result.internship_excluded_count == 2


def test_formal_job_is_not_excluded_for_preferred_internship_experience():
    result = filter_campus_year(
        [
            {
                "id": "formal-with-intern-experience",
                "title": "2027届校园招聘-系统工程师",
                "recruit_type": "正式",
                "requirement": "有智能驾驶相关实习经验者优先",
            }
        ],
        2027,
    )
    assert [job["id"] for job in result.jobs] == [
        "formal-with-intern-experience"
    ]
    assert result.internship_excluded_count == 0


def test_structured_intern_channel_is_excluded_and_counted_first():
    result = filter_campus_year(
        [
            {
                "id": "intern-2026",
                "title": "软件开发",
                "recruit_type": "校园招聘",
                "_source_scope": "intern",
                "description": "面向 2026 届学生",
            },
            {
                "id": "campus-2027",
                "title": "2027届软件开发工程师",
                "recruit_type": "校园招聘",
                "_source_scope": "campus",
            },
        ],
        2027,
    )
    assert [job["id"] for job in result.jobs] == ["campus-2027"]
    assert result.internship_excluded_count == 1


def test_campus_channel_without_year_is_kept_as_uncertain():
    result = filter_campus_year(
        [
            {
                "id": "moka-unknown-year",
                "title": "飞行控制工程师",
                "_source_scope": "校园招聘",
            },
            {
                "id": "moka-wrong-year",
                "title": "2026届飞行控制工程师",
                "_source_scope": "校园招聘",
            },
        ],
        2027,
    )
    assert [job["id"] for job in result.jobs] == ["moka-unknown-year"]
    assert result.uncertain_count == 1


def test_structured_social_channel_is_not_promoted_by_campus_words_in_body():
    result = filter_campus_year(
        [
            {
                "id": "recruiter",
                "title": "高级招聘岗",
                "description": "负责校园招聘与应届生招聘项目",
                "_source_scope": "social",
                "recruit_type": "社会招聘",
            },
            {
                "id": "campus",
                "title": "算法工程师",
                "_source_scope": "campus",
                "recruit_type": "校园招聘",
            },
        ],
        2027,
    )
    assert [job["id"] for job in result.jobs] == ["campus"]


def test_beisen_requisition_id_is_not_mistaken_for_a_graduation_year():
    result = filter_campus_year(
        [
            {
                "id": "390845123",
                "title": "AI产品工程师(J11820)",
                "recruit_type": "校园招聘",
                "_source_scope": "campus",
            },
            {
                "id": "390843659",
                "title": "2027届校园大使(J11656)",
                "recruit_type": "校园招聘",
                "_source_scope": "campus",
            },
        ],
        2027,
    )

    assert [job["id"] for job in result.jobs] == ["390845123", "390843659"]
    assert result.uncertain_count == 1
    assert result.year_conflict_count == 0


def test_named_2027_campus_project_is_not_marked_uncertain():
    result = filter_campus_year(
        [
            {
                "id": "dji-2027",
                "title": "控制算法工程师",
                "projectName": "DJI 大疆 2027 “拓疆者”校园招聘",
                "recruit_type": "校园招聘",
            }
        ],
        2027,
    )
    assert [job["id"] for job in result.jobs] == ["dji-2027"]
    assert result.uncertain_count == 0
