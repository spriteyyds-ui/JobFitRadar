#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hiring_radar local-parser：北森(Beisen i-Talent / zhiye.com) 通用社招门户 → JSON(stdout)。

所有用北森招聘的公司共享同一接口 /api/Jobad/GetJobAdPageList，只差一个子域名 slug。
裸 HTTP 直调（无需登录/cookie/JS，门户首页是 SPA 但该接口公开），一个脚本通吃所有 {slug}.zhiye.com 公司。
大型制造业/车企/家电/装备巨头多用北森，是产业信号的重要补充。

用法: python3 beisen.py <slug> <company> [keyword] [pages]
  例:  python3 beisen.py dreame 追觅 产品
"""
import json
import os
import random
import re
import ssl
import sys
import time
import urllib.request

CTX = ssl.create_default_context()
if os.environ.get("HIRING_RADAR_INSECURE") == "1":  # 默认验证 TLS 证书；仅拦截式代理(证书被替换)时设此环境变量关闭
    CTX.check_hostname = False
    CTX.verify_mode = ssl.CERT_NONE
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


CHANNELS = {
    "1": "social",
    "2": "campus",
    "3": "intern",
}


def _error_label(exc):
    """保留公开接口失败的根因，同时限制日志长度。"""

    reason = getattr(exc, "reason", None)
    detail = str(reason if reason is not None else exc).strip()
    detail = re.sub(r"\s+", " ", detail)
    if not detail:
        return type(exc).__name__
    return f"{type(exc).__name__}({detail[:240]})"


def _call(
    slug,
    keyword,
    page,
    size,
    category="1",
    *,
    host="",
    portal_id="",
    jobs_path="",
):
    # 北森通用分类：1 社招、2 校招、3 实习。
    scope = CHANNELS.get(str(category), "social")
    host = host or f"{slug}.zhiye.com"
    referer_path = jobs_path or f"/{scope}/jobs"
    body = {"PageIndex": page, "PageSize": size, "LocId": [], "Category": [str(category)],
            "KeyWords": keyword or "", "SpecialType": 0, "PortalId": portal_id,
            "DisplayFields": ["Category", "Kind", "LocId", "PostDate", "Salary"]}
    headers = {"User-Agent": UA, "Content-Type": "application/json", "Accept": "application/json",
               "Origin": f"https://{host}", "Referer": f"https://{host}{referer_path}"}
    req = urllib.request.Request(f"https://{host}/api/Jobad/GetJobAdPageList",
                                 data=json.dumps(body).encode(), headers=headers)
    return json.load(urllib.request.urlopen(req, timeout=25, context=CTX))


def fetch(
    slug,
    company,
    keyword="",
    pages=8,
    limit=50,
    categories=("1", "2", "3"),
    *,
    host="",
    portal_id="",
    jobs_path="",
):
    if not re.fullmatch(r"[A-Za-z0-9-]+", slug or ""):
        sys.exit("[beisen] slug 非法（应为 {slug}.zhiye.com 的子域名，如 dreame）")
    unique = {}
    failures = []
    for category in categories:
        category_total = 0
        category_seen = 0
        for pg in range(pages):
            d = None
            last_error = ""
            for attempt in range(3):
                try:
                    if host or portal_id or jobs_path:
                        d = _call(
                            slug,
                            keyword,
                            pg,
                            limit,
                            str(category),
                            host=host,
                            portal_id=portal_id,
                            jobs_path=jobs_path,
                        )
                    else:
                        d = _call(
                            slug, keyword, pg, limit, str(category)
                        )
                    break
                except Exception as exc:
                    last_error = _error_label(exc)
                    if attempt < 2:
                        time.sleep(float(2**attempt))
            if d is None:
                failures.append(f"{category}:{pg}:{last_error or 'unknown'}")
                break
            posts = d.get("Data") or []
            category_total = int(d.get("Count") or 0)
            if not posts:
                break
            scope = CHANNELS.get(str(category), "social")
            for j in posts:
                jid = str(j.get("JobAdId", "") or j.get("Id", ""))
                title = j.get("JobAdName", "")
                m = re.search(r"\(J\d+\)", title)
                unique[jid] = {
                    **j,
                    "title": title,
                    "company": company,
                    "location": ", ".join(j.get("LocNames") or []),
                    "type": j.get("Category", ""),
                    "recruit_type": j.get("Category", ""),
                    "date": j.get("PostDate", ""),
                    "req_id": m.group(0).strip("()") if m else "",
                    "comp": j.get("Salary", "") or "",
                    "description": j.get("Duty", "") or "",
                    "requirement": j.get("Require", "") or "",
                    "jd": "\n\n".join(
                        value
                        for value in (
                            j.get("Duty", "") or "",
                            j.get("Require", "") or "",
                        )
                        if value
                    ),
                    "url": (
                        f"https://{host or f'{slug}.zhiye.com'}"
                        f"{jobs_path or f'/{scope}/jobs'}"
                    ),
                    "id": jid,
                    "_source_scope": scope,
                }
            category_seen += len(posts)
            if len(posts) < limit or category_seen >= category_total:
                break
            time.sleep(random.uniform(0.5, 1.5))
        if category_seen < category_total:
            failures.append(
                f"{category}:incomplete:{category_seen}/{category_total}"
            )
    if failures:
        raise RuntimeError("北森公开岗位接口请求失败：" + ", ".join(failures))
    return list(unique.values())


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit("用法: beisen.py <slug> <company> [keyword] [pages]")
    slug, company = sys.argv[1], sys.argv[2]
    kw = sys.argv[3] if len(sys.argv) > 3 else ""
    pg = int(sys.argv[4]) if len(sys.argv) > 4 else 8
    print(json.dumps(fetch(slug, company, kw, pg), ensure_ascii=False))
