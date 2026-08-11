#!/usr/bin/env python3
"""Windows 图形启动器：在内存中接收完整招聘 URL 并运行主流程。"""

from __future__ import annotations

import argparse
import logging
import queue
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from typing import Any

import main as job_finder
import results_viewer
from crawler.security import RedactingFilter, sanitize_text


ROOT = Path(__file__).resolve().parent


def build_job_arguments(url: str) -> argparse.Namespace:
    """构造与 `python main.py --url ...` 等价的参数，但不创建含 URL 的子进程。"""

    return argparse.Namespace(
        url=url,
        input=None,
        crawl_only=False,
        analyze_only=False,
        profile=job_finder.DEFAULT_PROFILE,
        rules=job_finder.DEFAULT_RULES,
        output_dir=job_finder.DEFAULT_OUTPUT,
        limit=10,
        browser_mode=False,
        headless_browser=False,
        verbose=False,
    )


class QueueLogHandler(logging.Handler):
    def __init__(self, messages: queue.Queue[tuple[str, Any]]) -> None:
        super().__init__()
        self.messages = messages

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.messages.put(("log", self.format(record)))
        except Exception:
            self.handleError(record)


class Launcher:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.messages: queue.Queue[tuple[str, Any]] = queue.Queue()
        self.running = False

        root.title("校招岗位采集与个人匹配")
        root.geometry("820x560")
        root.minsize(680, 460)

        style = ttk.Style(root)
        if "vista" in style.theme_names():
            style.theme_use("vista")
        style.configure("Title.TLabel", font=("Microsoft YaHei UI", 18, "bold"))
        style.configure("Hint.TLabel", foreground="#475569")
        style.configure("Primary.TButton", font=("Microsoft YaHei UI", 10, "bold"))

        outer = ttk.Frame(root, padding=24)
        outer.pack(fill="both", expand=True)

        ttk.Label(
            outer,
            text="校招岗位采集与个人匹配",
            style="Title.TLabel",
        ).pack(anchor="w")
        ttk.Label(
            outer,
            text=(
                "粘贴任一已支持招聘网站的岗位列表或校招主页 URL。工具会先采集"
                "全部可见岗位，再按个人画像筛选 2027 届校招并分析。"
            ),
            style="Hint.TLabel",
            wraplength=760,
        ).pack(anchor="w", pady=(8, 18))

        ttk.Label(outer, text="完整招聘 URL").pack(anchor="w")
        self.url = tk.StringVar()
        self.url_entry = ttk.Entry(outer, textvariable=self.url)
        self.url_entry.pack(fill="x", pady=(6, 10), ipady=7)

        action_row = ttk.Frame(outer)
        action_row.pack(fill="x")
        self.start_button = ttk.Button(
            action_row,
            text="开始采集并分析",
            style="Primary.TButton",
            command=self.start,
        )
        self.start_button.pack(side="left")
        ttk.Button(
            action_row,
            text="查看上次结果",
            command=lambda: results_viewer.open_report(show_dialog=True),
        ).pack(side="left", padx=(10, 0))
        self.status = tk.StringVar(value="等待输入 URL")
        ttk.Label(action_row, textvariable=self.status, style="Hint.TLabel").pack(
            side="left", padx=16
        )

        ttk.Separator(outer).pack(fill="x", pady=18)
        ttk.Label(outer, text="脱敏运行日志").pack(anchor="w")
        log_frame = ttk.Frame(outer)
        log_frame.pack(fill="both", expand=True, pady=(6, 0))
        self.log = tk.Text(
            log_frame,
            wrap="word",
            state="disabled",
            font=("Consolas", 9),
            background="#f8fafc",
            foreground="#0f172a",
            relief="solid",
            borderwidth=1,
        )
        scrollbar = ttk.Scrollbar(log_frame, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=scrollbar.set)
        self.log.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

        self._install_log_handler()
        self.root.after(100, self._drain_messages)
        self.url_entry.focus_set()

    def _install_log_handler(self) -> None:
        logger = logging.getLogger("job_finder")
        logger.handlers.clear()
        handler = QueueLogHandler(self.messages)
        handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        handler.addFilter(RedactingFilter())
        logger.addHandler(handler)
        logger.setLevel(logging.INFO)
        logger.propagate = False

    def _append_log(self, text: str) -> None:
        self.log.configure(state="normal")
        self.log.insert("end", f"{text}\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _drain_messages(self) -> None:
        try:
            while True:
                kind, value = self.messages.get_nowait()
                if kind == "log":
                    self._append_log(str(value))
                elif kind == "done":
                    self.running = False
                    self.start_button.configure(state="normal")
                    self.url_entry.configure(state="normal")
                    exit_code = int(value)
                    if exit_code == 0:
                        self.status.set("已完成，结果位于 output")
                    else:
                        self.status.set(f"未完成（退出码 {exit_code}），请查看日志")
        except queue.Empty:
            pass
        self.root.after(100, self._drain_messages)

    def start(self) -> None:
        if self.running:
            return
        url = self.url.get().strip()
        if not url:
            messagebox.showwarning("缺少 URL", "请先粘贴完整招聘 URL。")
            self.url_entry.focus_set()
            return
        if not url.lower().startswith("https://"):
            messagebox.showwarning("URL 无效", "招聘 URL 必须以 https:// 开头。")
            self.url_entry.focus_set()
            return

        self.running = True
        self.start_button.configure(state="disabled")
        self.url_entry.configure(state="disabled")
        self.status.set("正在采集全部岗位；飞书需要时会自动打开 Edge")
        self._append_log("启动任务。完整 URL 已保留在内存中，后续日志会自动脱敏。")

        thread = threading.Thread(
            target=self._run_job,
            args=(url,),
            name="job-finder-worker",
            daemon=True,
        )
        thread.start()

    def _run_job(self, url: str) -> None:
        try:
            exit_code = job_finder.run(build_job_arguments(url))
        except Exception as exc:
            logging.getLogger("job_finder").error(
                "启动失败：%s", sanitize_text(str(exc))
            )
            exit_code = 1
        self.messages.put(("done", exit_code))


def check_launcher() -> int:
    args = build_job_arguments(
        "https://careers.oppo.com/university/oppo/campus/post"
    )
    assert args.url.startswith("https://")
    assert args.output_dir == ROOT / "output"
    assert args.limit == 10
    assert not args.headless_browser
    print("launcher check passed")
    return 0


def main() -> int:
    if "--check" in sys.argv:
        return check_launcher()
    root = tk.Tk()
    Launcher(root)
    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
