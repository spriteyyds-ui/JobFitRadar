"""透明、可解释的规则评分器。"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Iterable


def load_json(path: Path) -> dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"配置必须是 JSON 对象：{path}")
    return data


def _contains(text: str, keyword: str) -> bool:
    """Match ASCII technical terms as tokens instead of arbitrary substrings.

    A plain substring check makes short skills dangerously noisy in English
    descriptions: CAN matched ``Candidates``, PID matched ``rapid`` and HIL
    matched ``while``. Chinese phrases and mixed phrases still use their
    natural substring semantics, while an ASCII-alphanumeric edge must not be
    adjacent to another ASCII-alphanumeric character.
    """

    needle = keyword.strip().casefold()
    if not needle:
        return False
    left = r"(?<![a-z0-9])" if needle[0].isascii() and needle[0].isalnum() else ""
    right = r"(?![a-z0-9])" if needle[-1].isascii() and needle[-1].isalnum() else ""
    return re.search(f"{left}{re.escape(needle)}{right}", text.casefold()) is not None


def _hits(text: str, keywords: Iterable[str]) -> list[str]:
    return [keyword for keyword in keywords if _contains(text, keyword)]


def _unique(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        if item and item not in seen:
            seen.add(item)
            result.append(item)
    return result


def _profile_list(profile: dict[str, Any], *path: str) -> list[str]:
    value: Any = profile
    for key in path:
        if not isinstance(value, dict):
            return []
        value = value.get(key)
    if not isinstance(value, list):
        return []
    return [str(item) for item in value if isinstance(item, (str, int, float))]


def _profile_skill_variants(skill: str) -> list[str]:
    variants = [skill]
    ascii_terms = re.findall(r"[A-Za-z][A-Za-z0-9+.-]*", skill)
    variants.extend(term for term in ascii_terms if len(term) >= 2)
    for suffix in ("数据分析", "问题分析", "系统开发", "系统集成", "测试脚本", "控制"):
        if skill.endswith(suffix) and len(skill) > len(suffix):
            variants.append(skill[: -len(suffix)])
    return _unique(variants)


def _recommendation(score: int, rules: dict[str, Any]) -> str:
    for threshold, label in rules["recommendation_thresholds"]:
        if score >= int(threshold):
            return str(label)
    return "不建议优先投递"


def _full_text(job: dict[str, Any]) -> str:
    # 明确同时纳入标题、职责、要求、职能、城市、学历代码。
    parts = [
        job.get("title", ""),
        job.get("description", ""),
        job.get("requirement", ""),
        job.get("job_function", ""),
        job.get("job_function_parent", ""),
        " ".join(job.get("cities") or []),
        str(job.get("required_degree_code") or ""),
    ]
    return "\n".join(str(part) for part in parts).lower()


def _technical_pm_signals(
    job: dict[str, Any],
    text: str,
    rules: dict[str, Any],
) -> tuple[list[str], list[str], list[str], list[str]]:
    """Return title, responsibility, capability-group and engineering signals.

    Technical project management is judged from the work itself, not from
    whether the candidate previously held a formal project-manager title.
    Capability groups prevent a JD that merely mentions "项目管理" from
    receiving the same score as one covering requirements, issues, versions,
    risk, coordination and delivery.
    """

    title_function = f"{job.get('title', '')}\n{job.get('job_function', '')}".lower()
    title_hits = _hits(title_function, rules.get("technical_pm_title_keywords") or [])
    keyword_hits = _hits(text, rules.get("technical_pm_keywords") or [])
    group_hits: list[str] = []
    for group, keywords in (rules.get("technical_pm_core_groups") or {}).items():
        if any(_contains(text, keyword) for keyword in keywords):
            group_hits.append(str(group))
    engineering_hits = _hits(
        text, rules.get("technical_pm_engineering_keywords") or []
    )
    return title_hits, keyword_hits, group_hits, engineering_hits


def _direction_score(
    job: dict[str, Any],
    text: str,
    rules: dict[str, Any],
    matched: list[str],
    gaps: list[str],
) -> int:
    title = str(job.get("title") or "").lower()
    preferred = _hits(text, rules["preferred_direction_keywords"])
    systems = _hits(text, rules["system_role_keywords"])
    technical_pm_titles, technical_pm, technical_pm_groups, pm_engineering = (
        _technical_pm_signals(job, text, rules)
    )
    business_ops = _hits(text, rules["business_operation_keywords"])
    avoid = _hits(f"{title}\n{job.get('job_function', '')}".lower(), rules["avoid_keywords"])
    llm = _hits(text, rules["llm_research_keywords"])

    score = min(24, 5 + len(preferred) * 3) if preferred else 3
    strong_technical_pm = bool(pm_engineering) and (
        len(technical_pm_groups) >= 4
        or (bool(technical_pm_titles) and len(technical_pm_groups) >= 3)
    )
    if strong_technical_pm and len(business_ops) <= 1:
        score = 30
        matched.append(
            f"软件技术项目管理匹配：{', '.join(technical_pm_groups[:5])}"
        )
    elif technical_pm_titles and len(technical_pm_groups) >= 2 and len(business_ops) <= 1:
        score = min(28, 22 + len(technical_pm_groups) * 2)
        matched.append(
            f"技术项目管理职责：{', '.join(technical_pm_groups[:4])}"
        )
    elif systems:
        score = min(30, 20 + len(systems) * 2)
        if (
            any(keyword in title for keyword in ("智能驾驶", "自动驾驶", "线控底盘", "线控转向"))
            and any(keyword.lower() in title for keyword in systems)
        ):
            score = 30
        matched.append(f"方向匹配：{', '.join(systems[:4])}")
    elif len(technical_pm_groups) >= 3 and pm_engineering and len(business_ops) <= 1:
        score = min(28, 20 + len(technical_pm_groups) * 2)
        matched.append(
            f"可迁移的技术项目管理职责：{', '.join(technical_pm_groups[:4])}"
        )
    elif len(technical_pm) >= 2 and len(business_ops) <= 1:
        score = min(24, 16 + len(technical_pm))
        matched.append(f"技术项目管理要素：{', '.join(technical_pm[:4])}")
    elif business_ops:
        score = min(score, 10 if len(technical_pm) < 2 else 16)
        gaps.append(f"岗位偏业务运营：{', '.join(business_ops[:3])}")
    elif preferred:
        matched.append(f"相关方向：{', '.join(preferred[:4])}")

    # “智能辅助驾驶”本身不是高分信号，必须有系统/集成/控制/验证等证据。
    if "智能辅助驾驶" in text and not systems and not strong_technical_pm:
        score = min(score, 18)
        gaps.append("仅出现智能辅助驾驶场景，缺少系统、集成、控制或验证职责证据")

    # 纯大模型/研究型岗位与个人当前经历存在显著跨度。
    llm_gate_hits = [
        hit
        for hit in llm
        if hit in {"强化学习", "顶会论文", "大规模训练", "分布式训练", "端到端", "世界模型"}
    ]
    if ("大模型算法" in title or "算法研究" in title) and len(llm_gate_hits) >= 2:
        score = min(score, 15)
        gaps.append(f"偏纯大模型算法研究：{', '.join(llm_gate_hits[:4])}")

    if avoid:
        score = min(score, 6)
        gaps.append(f"岗位方向与避开项重合：{', '.join(avoid[:3])}")
    return max(0, min(30, score))


def _skill_score(
    text: str,
    rules: dict[str, Any],
    profile: dict[str, Any],
    matched: list[str],
    gaps: list[str],
) -> int:
    match_weights: dict[str, int] = {}
    aliases = rules.get("skill_aliases") or {}
    for skill, variants in aliases.items():
        if any(_contains(text, variant) for variant in variants):
            match_weights[str(skill)] = 3

    technical_skills = profile.get("technical_skills") or {}
    if isinstance(technical_skills, dict):
        tiers = (
            ("strong", 3),
            ("proficient_or_project_based", 2),
            ("basic_or_learning", 1),
            ("engineering_capabilities", 2),
        )
        for tier, weight in tiers:
            for skill in _profile_list(profile, "technical_skills", tier):
                variants = _profile_skill_variants(skill)
                if any(_contains(text, variant) for variant in variants):
                    match_weights[skill] = max(match_weights.get(skill, 0), weight)

    matches = list(match_weights)
    if matches:
        matched.append(f"技术能力：{', '.join(matches[:7])}")

    score = min(25, sum(match_weights.values()))
    if any(item in matches for item in ("系统集成", "功能验证", "自动驾驶问题定位")):
        score = min(25, score + 3)

    weak_patterns = {
        "Java后端": ("java", "后端"),
        "Android开发": ("android",),
        "纯视觉感知研究": ("视觉感知", "感知算法"),
        "大规模分布式训练": ("大规模训练", "分布式训练"),
        "顶会论文": ("顶会", "论文"),
        "强化学习量产经验": ("强化学习",),
        "供应链运筹优化": ("运筹", "供应链算法"),
    }
    for label, patterns in weak_patterns.items():
        if all(pattern in text for pattern in patterns):
            gaps.append(f"能力缺口：{label}")
            score = max(0, score - 3)

    platform_gaps = {
        "AUTOSAR": ("autosar",),
        "ASPICE": ("aspice",),
        "功能安全": ("功能安全", "iso 26262"),
        "HiL量产测试平台": ("dspace", "carmaker", "simulink"),
        "车载网络": ("doip", "automotive ethernet"),
        "端侧部署优化": ("cuda", "tensorrt", "onnx runtime", "tvm", "模型量化"),
        "车辆动力学与标定": ("carsim", "adams", "vi-grade", "多体动力学", "轮胎模型"),
        "后端测试平台": ("fastapi", "消息队列", "测试管理平台"),
    }
    for label, variants in platform_gaps.items():
        if any(_contains(text, pattern) for pattern in variants):
            gaps.append(f"能力缺口：{label} 深入项目经验")
    # 平台和工具缺口只作为复核提示；只有任职要求明确把它写成核心门槛时，
    # 才由 _hard_requirement_score 扣分，避免把“优先/加分项”误判成淘汰项。
    return max(0, min(25, score))


def _experience_score(
    text: str,
    rules: dict[str, Any],
    matched: list[str],
) -> int:
    themes: list[str] = []
    for theme, keywords in (rules.get("experience_themes") or {}).items():
        if any(_contains(text, keyword) for keyword in keywords):
            themes.append(theme)
    if themes:
        matched.append(f"经历可迁移：{', '.join(themes[:5])}")
    score = len(themes) * 4
    if "智能辅助驾驶集成验证" in themes:
        score += 4
    if "车载网络与执行器联调" in themes:
        score += 2
    if "软件问题与版本管理" in themes:
        score += 2
    if "风险与交付闭环" in themes:
        score += 2
    return min(20, score)


def _education_score(
    job: dict[str, Any],
    text: str,
    matched: list[str],
    gaps: list[str],
    hard_risks: list[str],
) -> int:
    requirement = str(job.get("requirement") or "").lower()
    relevant_major = any(
        keyword in requirement
        for keyword in (
            "人工智能",
            "计算机",
            "软件工程",
            "自动化",
            "控制",
            "电气",
            "车辆",
            "汽车",
            "机器人",
        )
    )
    if "博士" in requirement and any(
        marker in requirement for marker in ("博士及以上", "必须博士", "博士学历")
    ):
        hard_risks.append("学历门槛可能要求博士")
        return 2
    if "硕士" in requirement:
        matched.append("学历：硕士背景符合")
        return 10 if relevant_major else 9
    if any(marker in requirement for marker in ("本科及以上", "本科或以上", "本科以上")):
        matched.append("学历：高于本科及以上门槛")
        return 10 if relevant_major else 9
    if job.get("required_degree_code") is not None:
        matched.append("学历：岗位提供学历代码，具体含义需在投递页复核")
        return 8
    gaps.append("岗位未提供明确学历文字，需在投递页复核")
    return 8


def _career_score(
    job: dict[str, Any],
    text: str,
    rules: dict[str, Any],
    profile: dict[str, Any],
) -> int:
    score = 5
    pm_titles, _pm_keywords, pm_groups, pm_engineering = _technical_pm_signals(
        job, text, rules
    )
    if _hits(text, rules["system_role_keywords"]):
        score += 3
    if pm_engineering and (
        len(pm_groups) >= 4 or (pm_titles and len(pm_groups) >= 3)
    ):
        score += 5
    elif pm_titles and len(pm_groups) >= 2:
        score += 3
    elif len(pm_groups) >= 3 and pm_engineering:
        score += 3
    elif len(pm_groups) >= 2:
        score += 2
    if _hits(text, rules["business_operation_keywords"]):
        score -= 3
    title_function = f"{job.get('title', '')} {job.get('job_function', '')}".lower()
    if _hits(title_function, rules["avoid_keywords"]):
        score = 0
    preferred_locations = set(
        _profile_list(profile, "career_goal", "preferred_locations")
        or _profile_list(profile, "preferred_locations")
    )
    cities = set(job.get("cities") or [])
    if preferred_locations:
        if cities & preferred_locations:
            score += 1
        elif cities:
            score -= 1
    return max(0, min(10, score))


def _hard_requirement_score(
    job: dict[str, Any],
    text: str,
    rules: dict[str, Any],
    gaps: list[str],
    hard_risks: list[str],
) -> int:
    requirement = str(job.get("requirement") or "").lower()
    score = 5

    year_matches = [
        int(value)
        for value in re.findall(r"(\d+)\s*年(?:及以上|以上)?(?:相关)?(?:工作)?经验", requirement)
    ]
    if year_matches and max(year_matches) >= 2:
        years = max(year_matches)
        hard_risks.append(f"要求 {years} 年相关经验，校招生需重点确认")
        score -= 3

    hard_gap_keywords = {
        "强化学习": "强化学习经验",
        "顶会": "顶会论文/科研成果",
        "大规模训练": "大规模训练经验",
        "分布式训练": "分布式训练经验",
        "端到端量产": "端到端量产经验",
        "android": "Android 开发经验",
        "cuda": "CUDA 底层部署优化经验",
        "tensorrt": "TensorRT 底层部署优化经验",
        "tvm": "TVM/AI 编译器经验",
        "ai编译器": "AI 编译器经验",
        "carsim": "CarSim 车辆动力学经验",
        "adams": "ADAMS 多体动力学经验",
        "vi-grade": "VI-grade 车辆动力学经验",
        "多体动力学": "多体动力学经验",
    }
    requirement_sentences = [
        sentence.strip()
        for sentence in re.split(r"[。\n；;]", requirement)
        if sentence.strip()
    ]
    for keyword, label in hard_gap_keywords.items():
        if any(
            keyword in sentence
            and not any(soft in sentence for soft in ("优先", "加分"))
            and any(
                marker in sentence
                for marker in (
                    "必须",
                    "精通",
                    "核心要求",
                    "要求",
                    "具备",
                    "量产经验",
                    "顶会",
                )
            )
            for sentence in requirement_sentences
        ):
            hard_risks.append(f"强门槛：{label}")
            score -= 1

    # 优先和加分项只作为普通缺口提示，不计入硬性风险或硬性扣分。
    soft_matches = [
        sentence.strip()
        for sentence in re.split(r"[。\n；;]", str(job.get("requirement") or ""))
        if ("优先" in sentence or "加分项" in sentence) and sentence.strip()
    ]
    if soft_matches:
        gaps.append("存在优先/加分项，未作为硬性淘汰条件")

    if "2027届" in text:
        score = min(5, score + 1)
    return max(0, min(5, score))


def score_job(
    job: dict[str, Any],
    profile: dict[str, Any],
    rules: dict[str, Any],
) -> dict[str, Any]:
    text = _full_text(job)
    matched: list[str] = []
    gaps: list[str] = []
    hard_risks: list[str] = []

    direction = _direction_score(job, text, rules, matched, gaps)
    skill = _skill_score(text, rules, profile, matched, gaps)
    experience = _experience_score(text, rules, matched)
    experience_entries: list[str] = []
    for key in ("projects", "current_experience", "experiences"):
        values = profile.get(key)
        if not isinstance(values, list):
            continue
        for value in values:
            if isinstance(value, str):
                experience_entries.append(value)
            elif isinstance(value, dict):
                for field in ("name", "role", "description", "work_directions", "evidence"):
                    item = value.get(field)
                    if isinstance(item, list):
                        experience_entries.extend(str(entry) for entry in item)
                    elif item:
                        experience_entries.append(str(item))
    experience_hits = [item for item in experience_entries if len(item.strip()) >= 2 and _contains(text, item)]
    if experience_hits:
        experience = min(20, experience + min(4, len(experience_hits)))
        matched.append(f"画像经历命中：{', '.join(experience_hits[:3])}")
    education = _education_score(job, text, matched, gaps, hard_risks)
    career = _career_score(job, text, rules, profile)
    hard = _hard_requirement_score(job, text, rules, gaps, hard_risks)
    custom_bonus = _profile_list(profile, "custom_bonus")
    custom_risks = _profile_list(profile, "custom_risks")
    bonus_hits = [item for item in custom_bonus if _contains(text, item)]
    risk_hits = [item for item in custom_risks if _contains(text, item)]
    if bonus_hits:
        career = min(10, career + min(3, len(bonus_hits)))
        matched.append(f"画像加分项命中：{', '.join(bonus_hits[:3])}")
    if risk_hits:
        career = max(0, career - min(4, len(risk_hits) * 2))
        gaps.append(f"画像风险项命中：{', '.join(risk_hits[:3])}")
    total = max(0, min(100, direction + skill + experience + education + career + hard))
    recommendation = _recommendation(total, rules)
    matched = _unique(matched)
    gaps = _unique(gaps)
    hard_risks = _unique(hard_risks)
    if matched:
        reason = f"{matched[0]}；"
    else:
        reason = "与当前画像的直接匹配证据较少；"
    if hard_risks:
        reason += f"首要风险：{hard_risks[0]}"
    elif gaps:
        reason += f"主要短板：{gaps[0]}"
    else:
        reason += "暂未识别明显硬性风险"

    return {
        "total_score": total,
        "direction_score": direction,
        "skill_score": skill,
        "experience_score": experience,
        "education_score": education,
        "career_value_score": career,
        "hard_requirement_score": hard,
        "matched_points": matched,
        "gaps": gaps,
        "hard_risks": hard_risks,
        "recommendation": recommendation,
        "recommendation_reason": reason,
    }


def rank_jobs(
    jobs: Iterable[dict[str, Any]],
    profile: dict[str, Any],
    rules: dict[str, Any],
) -> list[dict[str, Any]]:
    ranked = [{**job, **score_job(job, profile, rules)} for job in jobs]
    ranked.sort(
        key=lambda item: (
            -int(item["total_score"]),
            len(item["hard_risks"]),
            str(item.get("title") or ""),
            str(item.get("id") or ""),
        )
    )
    for index, item in enumerate(ranked, start=1):
        item["rank"] = index
    return ranked
