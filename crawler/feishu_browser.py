"""Playwright 浏览器兜底。

浏览器只监听岗位列表响应及其分页 offset，不调用 cookies()，不打印原始
referral URL，也不导出浏览器状态。
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path
from typing import Any

from .feishu_api import CrawlResult, TransientRequestError, crawl_paginated
from .security import sanitize_text, sanitize_url
from .url_parser import PortalConfig, with_page


class BrowserCrawlError(TransientRequestError):
    pass


class FeishuBrowserSession:
    def __init__(
        self,
        config: PortalConfig,
        profile_dir: Path,
        *,
        headless: bool = False,
        timeout_ms: int = 30_000,
        logger: logging.Logger | None = None,
    ) -> None:
        self.config = config
        self.profile_dir = profile_dir
        self.headless = headless
        self.timeout_ms = timeout_ms
        self.logger = logger or logging.getLogger("job_finder")
        self._playwright: Any = None
        self._context: Any = None
        self._page: Any = None
        self._current_page = 0

    def __enter__(self) -> "FeishuBrowserSession":
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:
            raise BrowserCrawlError(
                "未安装 Playwright，请先运行 pip install -r requirements.txt"
            ) from exc
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self._playwright = sync_playwright().start()
        launch_options = {
            "user_data_dir": str(self.profile_dir),
            "headless": self.headless,
            "viewport": {"width": 1440, "height": 960},
        }
        try:
            self._context = self._playwright.chromium.launch_persistent_context(
                channel="msedge", **launch_options
            )
            self.logger.info("浏览器兜底已使用本机 Microsoft Edge")
        except Exception as edge_error:
            self.logger.debug(
                "Edge 启动失败，尝试 Playwright Chromium：%s",
                sanitize_text(str(edge_error)),
            )
            try:
                self._context = self._playwright.chromium.launch_persistent_context(
                    **launch_options
                )
                self.logger.info("浏览器兜底已使用 Playwright Chromium")
            except Exception as chromium_error:
                self._playwright.stop()
                raise BrowserCrawlError(
                    "无法启动 Edge 或 Chromium，请运行 playwright install chromium："
                    f"{sanitize_text(str(chromium_error))}"
                ) from chromium_error
        self._page = self._context.pages[0] if self._context.pages else self._context.new_page()
        self._page.set_default_timeout(self.timeout_ms)
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        if self._context is not None:
            self._context.close()
        if self._playwright is not None:
            self._playwright.stop()

    @staticmethod
    def _is_job_response(response: Any) -> bool:
        job_endpoints = (
            "/api/v1/search/job/posts",
            "/api/v1/referral/sharing/search",
            "/api/v1/portal/sharing/search",
        )
        return (
            any(endpoint in response.url for endpoint in job_endpoints)
            and response.request.method.upper() == "POST"
        )

    def _captcha_visible(self) -> bool:
        try:
            body_text = self._page.locator("body").inner_text(timeout=2000)
        except Exception:
            return False
        markers = ("验证码", "安全验证", "完成验证", "拖动滑块", "captcha")
        lowered = body_text.lower()
        return any(marker.lower() in lowered for marker in markers)

    def _pause_for_captcha(self) -> None:
        if not self._captcha_visible():
            return
        self.logger.warning("浏览器检测到验证码，请在浏览器窗口中手动完成")
        if not sys.stdin.isatty():
            raise BrowserCrawlError("检测到验证码，但当前终端不可交互")
        input("完成验证码后按 Enter 继续；程序不会读取或导出 Cookie：")

    def _response_payload(self, response: Any, expected_offset: int) -> dict[str, Any]:
        if response.status != 200:
            raise BrowserCrawlError(f"浏览器接口返回 HTTP {response.status}")
        try:
            payload = response.json()
        except Exception as exc:
            raise BrowserCrawlError("浏览器捕获的岗位响应不是 JSON") from exc
        try:
            request_body = response.request.post_data_json
        except Exception as exc:
            raise BrowserCrawlError("无法解析浏览器岗位请求体") from exc
        actual_offset = request_body.get("offset") if isinstance(request_body, dict) else None
        if actual_offset != expected_offset:
            raise BrowserCrawlError(
                f"浏览器分页 offset 不匹配，期望 {expected_offset}，实际 {actual_offset}"
            )
        if not isinstance(payload, dict):
            raise BrowserCrawlError("浏览器岗位响应顶层不是对象")
        return payload

    def _navigate_and_capture(self, target_url: str, expected_offset: int) -> dict[str, Any]:
        self.logger.info(
            "浏览器打开 offset=%s：%s",
            expected_offset,
            sanitize_url(target_url),
        )
        try:
            with self._page.expect_response(
                self._is_job_response, timeout=self.timeout_ms
            ) as response_info:
                self._page.goto(
                    target_url, wait_until="domcontentloaded", timeout=self.timeout_ms
                )
            response = response_info.value
            return self._response_payload(response, expected_offset)
        except Exception as navigation_error:
            self._pause_for_captcha()
            raise BrowserCrawlError(
                f"修改 current 参数未捕获到有效岗位响应："
                f"{sanitize_text(str(navigation_error))}"
            ) from navigation_error

    def _click_next_and_capture(self, expected_offset: int) -> dict[str, Any]:
        candidates = [
            self._page.get_by_role("button", name="下一页"),
            self._page.get_by_text("下一页", exact=True),
            self._page.locator("[aria-label='下一页']"),
        ]
        for locator in candidates:
            try:
                if locator.count() == 0 or not locator.first.is_enabled():
                    continue
                with self._page.expect_response(
                    self._is_job_response, timeout=self.timeout_ms
                ) as response_info:
                    locator.first.click()
                return self._response_payload(response_info.value, expected_offset)
            except Exception:
                continue
        raise BrowserCrawlError("URL 翻页失败，页面上也没有可用的“下一页”按钮")

    def fetch_page(self, limit: int, offset: int) -> dict[str, Any]:
        page_number = offset // limit + 1
        target_url = with_page(self.config.input_url, page_number, limit)
        try:
            payload = self._navigate_and_capture(target_url, offset)
        except BrowserCrawlError:
            if page_number <= 1:
                raise
            payload = self._click_next_and_capture(offset)
        self._current_page = page_number
        return payload


def crawl_with_browser(
    config: PortalConfig,
    raw_pages_dir: Path,
    *,
    profile_dir: Path,
    limit: int = 10,
    headless: bool = False,
    logger: logging.Logger | None = None,
) -> CrawlResult:
    with FeishuBrowserSession(
        config,
        profile_dir,
        headless=headless,
        logger=logger,
    ) as session:
        return crawl_paginated(
            config=config,
            fetch_page=session.fetch_page,
            raw_pages_dir=raw_pages_dir,
            limit=limit,
            mode="browser",
            logger=logger,
        )
