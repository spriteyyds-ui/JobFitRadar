"""飞书岗位列表响应解析与岗位 ID 去重。"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable


class ResponseParseError(ValueError):
    pass


@dataclass(frozen=True)
class ParsedPage:
    count: int
    posts: list[dict[str, Any]]

    @property
    def ids(self) -> list[str]:
        return [str(post.get("id", "")) for post in self.posts]


def parse_job_response(payload: Any) -> ParsedPage:
    if not isinstance(payload, dict):
        raise ResponseParseError("接口响应不是 JSON 对象")
    if payload.get("code") != 0:
        message = str(payload.get("message") or "未知接口错误")
        raise ResponseParseError(f"接口返回 code={payload.get('code')}: {message}")
    data = payload.get("data")
    if not isinstance(data, dict):
        raise ResponseParseError("接口响应缺少 data 对象")
    posts = data.get("job_post_list")
    if posts is None:
        posts = []
    if not isinstance(posts, list) or any(not isinstance(post, dict) for post in posts):
        raise ResponseParseError("job_post_list 不是岗位对象数组")
    try:
        count = int(data.get("count") or 0)
    except (TypeError, ValueError) as exc:
        raise ResponseParseError("data.count 不是整数") from exc
    if count < 0:
        raise ResponseParseError("data.count 不能为负数")
    return ParsedPage(count=count, posts=posts)


def deduplicate_by_id(posts: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: set[str] = set()
    unique: list[dict[str, Any]] = []
    for post in posts:
        job_id = str(post.get("id", ""))
        if not job_id:
            continue
        if job_id in seen:
            continue
        seen.add(job_id)
        unique.append(post)
    return unique
