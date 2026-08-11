"""招聘网址自动识别。

已知自建站使用专用适配器；标准 ATS 复用 Hiring-Radar 的公开接口实现。
输入 URL 仅保存在运行内存中，repr 和日志只使用脱敏后的 source_url。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlsplit, urlunsplit

from .security import sanitize_url
from .url_parser import URLParseError, parse_recruitment_url

FEISHU_COMPANIES = {
    "nio.jobs.feishu.cn": "蔚来",
    "agirobot.jobs.feishu.cn": "智元机器人",
    "xiaopeng.jobs.feishu.cn": "小鹏汽车",
    "x2-robot.jobs.feishu.cn": "自变量机器人",
}

MOKA_PATH_MARKERS = {
    "social-recruitment",
    "campus-recruitment",
    "campus_apply",
    "campus-apply",
    "recommendation-apply",
}

MOKA_CUSTOM_COMPANIES = {
    "apply.careers.dji.com": "DJI 大疆",
}

BEISEN_CUSTOM_SITES = {
    "we.zyt.com": {
        "company": "深圳市卓驭科技有限公司",
        "portal_id": "bc107655-81f9-4b13-b330-f0f13d5dcd5a",
        "jobs_path": "/5/jobs",
    },
}


@dataclass(frozen=True)
class SourceSpec:
    kind: str
    host: str
    company: str
    source_url: str
    input_url: str = field(repr=False)
    slug: str = ""
    tenant: str = ""
    site: str = ""
    org_id: str = ""
    site_id: str = ""
    portal_id: str = ""
    jobs_path: str = ""


def _parts(url: str) -> tuple[str, list[str]]:
    try:
        parsed = urlsplit(url.strip())
    except (AttributeError, ValueError) as exc:
        raise URLParseError("招聘 URL 格式无效") from exc
    if parsed.scheme.lower() != "https":
        raise URLParseError("招聘 URL 必须使用 https")
    host = (parsed.hostname or "").lower()
    if not host or "." not in host:
        raise URLParseError("招聘 URL 缺少有效域名")
    return host, [part for part in parsed.path.split("/") if part]


def _prefer_https(url: str) -> str:
    """公开招聘入口若给出 HTTP，先升级到 HTTPS，绝不降级传输。"""

    try:
        parsed = urlsplit(url.strip())
    except (AttributeError, ValueError) as exc:
        raise URLParseError("招聘 URL 格式无效") from exc
    if parsed.scheme.lower() == "http":
        return urlunsplit(
            ("https", parsed.netloc, parsed.path, parsed.query, parsed.fragment)
        )
    return url.strip()


def detect_source(url: str) -> SourceSpec:
    url = _prefer_https(url)
    host, path = _parts(url)
    safe = sanitize_url(url)

    if host.endswith(".jobs.feishu.cn") or host == "jobs.feishu.cn":
        config = parse_recruitment_url(url)
        company = FEISHU_COMPANIES.get(host, host.split(".", 1)[0])
        return SourceSpec("feishu", host, company, safe, url)
    if host == "careers.oppo.com":
        return SourceSpec("oppo", host, "OPPO", safe, url)
    if host == "recruit.inovance.com":
        return SourceSpec("inovance", host, "汇川技术", safe, url)
    if host == "careers.pddglobalhr.com":
        return SourceSpec("pdd", host, "拼多多集团", safe, url)
    if host in {"jobs.bytedance.com", "job.toutiao.com"}:
        canonical = (
            "https://jobs.bytedance.com/campus/position"
            "?current=1&limit=100"
        )
        return SourceSpec(
            "bytedance",
            "jobs.bytedance.com",
            "字节跳动",
            canonical,
            canonical,
        )

    if host in {"boards.greenhouse.io", "job-boards.greenhouse.io"} and path:
        return SourceSpec("greenhouse", host, path[0], safe, url, slug=path[0])
    if host == "jobs.ashbyhq.com" and path:
        return SourceSpec("ashby", host, path[0], safe, url, slug=path[0])
    if host == "jobs.lever.co" and path:
        return SourceSpec("lever", host, path[0], safe, url, slug=path[0])
    if host == "jobs.smartrecruiters.com" and path:
        return SourceSpec("smartrecruiters", host, path[0], safe, url, slug=path[0])
    if host.endswith(".recruitee.com"):
        slug = host.removesuffix(".recruitee.com")
        return SourceSpec("recruitee", host, slug, safe, url, slug=slug)
    if host.endswith(".breezy.hr"):
        slug = host.removesuffix(".breezy.hr")
        return SourceSpec("breezy", host, slug, safe, url, slug=slug)
    if host.endswith(".bamboohr.com"):
        slug = host.removesuffix(".bamboohr.com")
        return SourceSpec("bamboohr", host, slug, safe, url, slug=slug)
    if ".jobs.personio." in host:
        slug = host.split(".jobs.personio.", 1)[0]
        return SourceSpec("personio", host, slug, safe, url, slug=slug)
    if host.endswith(".myworkdayjobs.com") and path:
        tenant = host.split(".", 1)[0]
        return SourceSpec(
            "workday", host, tenant, safe, url, tenant=tenant, site=path[0]
        )
    if host == "app.mokahr.com" or any(
        part in MOKA_PATH_MARKERS for part in path
    ):
        try:
            marker_index = next(
                index
                for index, part in enumerate(path)
                if part in MOKA_PATH_MARKERS
            )
            org_id, site_id = path[marker_index + 1 : marker_index + 3]
            if not site_id.isdigit():
                raise ValueError("site_id 不是数字")
        except (StopIteration, ValueError, IndexError) as exc:
            raise URLParseError(
                "Moka URL 中未找到招聘组织和站点编号"
            ) from exc
        return SourceSpec(
            "moka",
            host,
            MOKA_CUSTOM_COMPANIES.get(host, org_id),
            safe,
            url,
            org_id=org_id,
            site_id=site_id,
        )
    if host in BEISEN_CUSTOM_SITES:
        custom = BEISEN_CUSTOM_SITES[host]
        return SourceSpec(
            "beisen",
            host,
            custom["company"],
            safe,
            url,
            slug=host.split(".", 1)[0],
            portal_id=custom["portal_id"],
            jobs_path=custom["jobs_path"],
        )
    if host.endswith(".zhiye.com"):
        slug = host.removesuffix(".zhiye.com")
        return SourceSpec(
            "beisen",
            host,
            slug,
            safe,
            url,
            slug=slug,
            jobs_path="/campus/jobs",
        )

    legacy_hosts = {
        "join.qq.com": ("tencent", "腾讯"),
        "campus.163.com": ("netease", "网易"),
        "campus.game.163.com": ("netease", "网易游戏"),
        "hr.163.com": ("netease", "网易"),
        "zhaopin.jd.com": ("jd", "京东"),
        "campus.jd.com": ("jd", "京东"),
        "talent.baidu.com": ("baidu", "百度"),
        "career.unitree.com": ("unitree", "宇树科技"),
    }
    if host in legacy_hosts:
        kind, company = legacy_hosts[host]
        return SourceSpec(kind, host, company, safe, url)

    labels = host.split(".")
    generic_prefixes = {"www", "jobs", "job", "career", "careers", "talent", "recruit"}
    company = (
        labels[1]
        if len(labels) >= 3 and labels[0] in generic_prefixes
        else labels[0]
    )
    return SourceSpec("generic", host, company, safe, url)
