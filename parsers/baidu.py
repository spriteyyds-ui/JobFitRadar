#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hiring_radar local-parser：百度官方招聘 API → JSON(stdout)。

默认采集校园招聘。接口无需 Cookie，但必须携带招聘页 Referer。
"""
import os
import sys, json, ssl, time, urllib.error, urllib.request, urllib.parse

CTX = ssl.create_default_context()
if os.environ.get("HIRING_RADAR_INSECURE") == "1":  # 默认验证 TLS 证书；仅拦截式代理(证书被替换)时设此环境变量关闭
    CTX.check_hostname = False
    CTX.verify_mode = ssl.CERT_NONE
HEAD = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Accept-Encoding": "identity",
    "Connection": "close",
    "Content-Type": "application/x-www-form-urlencoded",
    "Referer": "https://talent.baidu.com/jobs/list?recruitType=GRADUATE",
}
API = "https://talent.baidu.com/httservice/getPostListNew"


def _request_page(form, retries=3):
    body = urllib.parse.urlencode(form).encode()
    last_error = None
    for attempt in range(retries):
        req = urllib.request.Request(API, data=body, headers=HEAD, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=25, context=CTX) as response:
                value = json.load(response)
            if not isinstance(value, dict) or value.get("status") not in {None, "ok"}:
                raise RuntimeError(str(value.get("message") or "百度接口返回错误"))
            return value
        except (urllib.error.URLError, TimeoutError, OSError, ssl.SSLError) as exc:
            last_error = exc
            if attempt < retries - 1:
                time.sleep(2**attempt)
    raise RuntimeError(f"百度岗位接口连续 {retries} 次请求失败：{last_error}")


def fetch(
    keyword="",
    pages=100,
    size=10,
    recruit_type="GRADUATE",
):  # 百度 pageSize 只接受小值(>20 报 Illegal argument)
    size = min(size, 20)  # 上限保护：百度 pageSize > 20 直接报错
    out = []
    for p in range(1, pages + 1):
        form = {
            "recruitType": recruit_type,
            "pageSize": size,
            "keyWord": keyword,
            "curPage": p,
            # 百度新版列表接口把空 projectType 也视为必填参数；缺失时
            # 会返回 status=ok 但 total/list 均为 0。
            "projectType": "",
        }
        d = _request_page(form)
        data = d.get("data") or {}
        rows = data.get("list") or []
        if not rows:
            break
        for j in rows:
            pid = str(j.get("postId", ""))
            out.append({
                **j,
                "title": j.get("name", ""),
                "company": "百度",
                "location": j.get("workPlace", ""),
                "dept": j.get("postType", "") or j.get("orgName", ""),
                "date": j.get("publishDate", "") or j.get("updateDate", ""),
                "description": j.get("workContent", ""),
                "requirement": j.get("serviceCondition", ""),
                "recruit_type": (
                    "校园招聘" if recruit_type == "GRADUATE" else recruit_type
                ),
                "url": (
                    f"https://talent.baidu.com/jobs/detail/{recruit_type}/{pid}"
                ),
                "id": pid,
            })
        if len(out) >= int(data.get("total") or 0):
            break
    return out


if __name__ == "__main__":
    kw = sys.argv[1] if len(sys.argv) > 1 else ""
    pg = int(sys.argv[2]) if len(sys.argv) > 2 else 6
    print(json.dumps(fetch(kw, pg), ensure_ascii=False))
