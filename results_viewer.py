#!/usr/bin/env python3
"""通过本机服务打开报告，并提供分析任务与历史记录接口。"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import shutil
import socket
import sys
import threading
import urllib.error
import urllib.request
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tkinter import Tk, messagebox
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import main as job_finder
from crawler.security import sanitize_text
from time_utils import beijing_iso, beijing_stamp


ROOT = Path(__file__).resolve().parent
OUTPUT_DIR = ROOT / "output"
REPORT_TEMPLATE = ROOT / "templates" / "report.html"
VIEWER_HOST = "127.0.0.1"
VIEWER_PORT = 8765
MAX_REQUEST_BYTES = 8192
MAX_ANALYSIS_URL_LENGTH = 4096
MAX_PROFILE_BYTES = 256 * 1024


class ExclusiveThreadingHTTPServer(ThreadingHTTPServer):
    """Prevent multiple viewer processes from sharing one Windows port."""

    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self) -> None:
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(
                socket.SOL_SOCKET,
                socket.SO_EXCLUSIVEADDRUSE,
                1,
            )
        super().server_bind()


_SERVER: ExclusiveThreadingHTTPServer | None = None
_SERVER_THREAD: threading.Thread | None = None


def _output_report() -> Path:
    return OUTPUT_DIR / "report.html"


def _build_job_arguments(url: str) -> argparse.Namespace:
    """Build the same in-memory analysis request used by the desktop launcher."""

    return argparse.Namespace(
        url=url,
        input=None,
        crawl_only=False,
        analyze_only=False,
        profile=job_finder.DEFAULT_PROFILE,
        rules=job_finder.DEFAULT_RULES,
        output_dir=OUTPUT_DIR,
        limit=10,
        browser_mode=False,
        headless_browser=False,
        verbose=False,
    )


def _task_message(log_line: str) -> str | None:
    if "验证码" in log_line:
        return "等待你在浏览器中完成验证"
    if "兜底" in log_line or "切换浏览器" in log_line:
        return "直接采集未完成，正在通过浏览器继续"
    if "采集统计" in log_line:
        return "岗位采集完成，正在生成匹配排名"
    if "最推荐岗位" in log_line:
        return "匹配排名已生成，正在整理报告"
    if "识别为" in log_line:
        return "已识别招聘入口，正在采集全部岗位"
    return None


class AnalysisLogHandler(logging.Handler):
    def __init__(self, manager: "AnalysisTaskManager", task_id: str) -> None:
        super().__init__()
        self.manager = manager
        self.task_id = task_id

    def emit(self, record: logging.LogRecord) -> None:
        try:
            self.manager.append_log(
                self.task_id,
                sanitize_text(self.format(record)),
            )
        except Exception:
            self.handleError(record)


class AnalysisTaskManager:
    """Run one local analysis at a time and expose only sanitized in-memory state."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._state: dict = {
            "task_id": None,
            "status": "idle",
            "message": "等待启动新的分析任务",
            "logs": [],
            "started_at": None,
            "finished_at": None,
            "report": None,
        }

    def snapshot(self) -> dict:
        with self._lock:
            return {
                **self._state,
                "logs": list(self._state["logs"]),
            }

    def start(self, url: str) -> tuple[bool, dict]:
        with self._lock:
            if self._state["status"] == "running":
                return False, {
                    **self._state,
                    "logs": list(self._state["logs"]),
                }
            task_id = uuid4().hex
            self._state = {
                "task_id": task_id,
                "status": "running",
                "message": "正在识别招聘网站",
                "logs": ["INFO 已接收任务，招聘网址仅保留在本机运行内存中。"],
                "started_at": beijing_iso(),
                "finished_at": None,
                "report": None,
            }
            thread = threading.Thread(
                target=self._run,
                args=(task_id, url),
                name=f"job-finder-web-{task_id[:8]}",
                daemon=True,
            )
            self._thread = thread
            state = {
                **self._state,
                "logs": list(self._state["logs"]),
            }
        thread.start()
        return True, state

    def append_log(self, task_id: str, line: str) -> None:
        with self._lock:
            if task_id != self._state["task_id"]:
                return
            logs = self._state["logs"]
            logs.append(line)
            if len(logs) > 160:
                del logs[:-160]
            message = _task_message(line)
            if message:
                self._state["message"] = message

    def _finish(
        self,
        task_id: str,
        *,
        status: str,
        message: str,
        report: str | None = None,
    ) -> None:
        with self._lock:
            if task_id != self._state["task_id"]:
                return
            self._state.update(
                {
                    "status": status,
                    "message": message,
                    "finished_at": beijing_iso(),
                    "report": report,
                }
            )

    def _run(self, task_id: str, url: str) -> None:
        logger = logging.getLogger("job_finder")
        handler = AnalysisLogHandler(self, task_id)
        handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
        logger.addHandler(handler)
        try:
            exit_code = job_finder.run(_build_job_arguments(url))
            if exit_code == 0:
                self._finish(
                    task_id,
                    status="succeeded",
                    message="分析已完成，正在打开最新结果",
                    report="/report.html",
                )
            else:
                self._finish(
                    task_id,
                    status="failed",
                    message=f"任务未完成（退出码 {exit_code}），请根据日志处理后重试",
                )
        except Exception as exc:
            message = sanitize_text(str(exc))
            self.append_log(task_id, f"ERROR 启动失败：{message}")
            self._finish(
                task_id,
                status="failed",
                message=f"启动失败：{message}",
            )
        finally:
            logger.removeHandler(handler)


ANALYSIS_TASK = AnalysisTaskManager()


def _validate_analysis_url(value: object) -> tuple[str | None, str | None]:
    if not isinstance(value, str):
        return None, "请提供完整招聘网址"
    url = value.strip()
    if not url:
        return None, "请提供完整招聘网址"
    if len(url) > MAX_ANALYSIS_URL_LENGTH:
        return None, "招聘网址过长，请检查后重试"
    try:
        parsed = urlsplit(url)
    except ValueError:
        return None, "招聘网址格式无效"
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        return None, "招聘网址必须是有效的 https:// 地址"
    return url, None


def ensure_report() -> Path:
    report = _output_report()
    if report.is_file():
        try:
            if report.stat().st_mtime_ns >= REPORT_TEMPLATE.stat().st_mtime_ns:
                return report
        except OSError:
            pass
    from exporters.history_exporter import ensure_history_report

    return ensure_history_report(OUTPUT_DIR, template_path=REPORT_TEMPLATE)


def _load_local_profile() -> dict:
    """Load the legacy-compatible local profile without sending it anywhere."""
    if not job_finder.DEFAULT_PROFILE.is_file():
        return {}
    try:
        payload = json.loads(job_finder.DEFAULT_PROFILE.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _profile_summary(profile: dict) -> dict:
    education = profile.get("education") if isinstance(profile.get("education"), dict) else {}
    career = profile.get("career_goal") if isinstance(profile.get("career_goal"), dict) else {}
    skills = profile.get("technical_skills") if isinstance(profile.get("technical_skills"), dict) else {}
    experiences = profile.get("current_experience")
    if not isinstance(experiences, list):
        experiences = profile.get("experiences") if isinstance(profile.get("experiences"), list) else []
    return {
        "has_profile": bool(profile),
        "graduation_year": education.get("graduation_year", ""),
        "degree": education.get("highest_degree", ""),
        "major": education.get("graduate_major", "") or education.get("undergraduate_major", ""),
        "target_roles": career.get("primary_target_role", ""),
        "directions": career.get("primary_directions", []),
        "cities": career.get("preferred_locations", []),
        "skill_count": sum(len(value) for value in skills.values() if isinstance(value, list)),
        "experience_count": len(experiences),
    }


def _profile_text_list(value: object, *, limit: int = 80) -> list[str]:
    if isinstance(value, str):
        value = re.split(r"[,，、\n]+", value)
    if not isinstance(value, list):
        return []
    result: list[str] = []
    seen: set[str] = set()
    for item in value:
        text = str(item or "").strip()
        if not text or len(text) > limit or text.casefold() in seen:
            continue
        seen.add(text.casefold())
        result.append(text)
    return result


def _normalize_profile_update(payload: object, current: dict) -> tuple[dict | None, str | None]:
    if not isinstance(payload, dict):
        return None, "画像内容格式无效"
    profile = dict(current)
    for key, value in payload.items():
        if key not in {"education", "career_goal", "technical_skills", "projects", "current_experience", "avoid_roles", "custom_bonus", "custom_risks", "candidate_summary"}:
            continue
        profile[key] = value
    education = profile.get("education") if isinstance(profile.get("education"), dict) else {}
    career = profile.get("career_goal") if isinstance(profile.get("career_goal"), dict) else {}
    skills = profile.get("technical_skills") if isinstance(profile.get("technical_skills"), dict) else {}
    education["highest_degree"] = str(education.get("highest_degree") or "").strip()[:40]
    education["graduate_school"] = str(education.get("graduate_school") or "").strip()[:160]
    education["graduate_major"] = str(education.get("graduate_major") or "").strip()[:120]
    try:
        education["graduation_year"] = int(education.get("graduation_year")) if education.get("graduation_year") not in ("", None) else ""
    except (TypeError, ValueError):
        return None, "毕业年份必须是数字"
    if education["graduation_year"] and not 1900 <= education["graduation_year"] <= 2200:
        return None, "毕业年份范围无效"
    career["primary_target_role"] = str(career.get("primary_target_role") or "").strip()[:160]
    for key in (
        "primary_directions",
        "secondary_directions",
        "preferred_locations",
        "preferred_industries",
    ):
        career[key] = _profile_text_list(career.get(key))
    for key in ("strong", "proficient_or_project_based", "basic_or_learning", "engineering_capabilities"):
        skills[key] = _profile_text_list(skills.get(key))
    experiences = profile.get("current_experience")
    if isinstance(experiences, list):
        normalized_experiences = []
        for item in experiences:
            if isinstance(item, dict):
                normalized_experiences.append(item)
            elif str(item or "").strip():
                normalized_experiences.append({"company": "", "role": "个人画像经历", "work_directions": [str(item).strip()]})
        profile["current_experience"] = normalized_experiences
    profile["education"] = education
    profile["career_goal"] = career
    profile["technical_skills"] = skills
    profile["projects"] = _profile_text_list(profile.get("projects"), limit=240)
    profile["avoid_roles"] = _profile_text_list(profile.get("avoid_roles"))
    profile["custom_bonus"] = _profile_text_list(profile.get("custom_bonus"), limit=160)
    profile["custom_risks"] = _profile_text_list(profile.get("custom_risks"), limit=160)
    profile["candidate_summary"] = str(profile.get("candidate_summary") or "").strip()[:2000]
    if not career["primary_target_role"] and not career["primary_directions"]:
        return None, "至少填写一个目标岗位或求职方向"
    return profile, None


def _save_local_profile(payload: object) -> tuple[dict | None, str | None, str | None]:
    current = _load_local_profile()
    profile, error = _normalize_profile_update(payload, current)
    if error:
        return None, error, None
    try:
        if job_finder.DEFAULT_PROFILE.is_file():
            backup_dir = ROOT / "backups" / "profile"
            backup_dir.mkdir(parents=True, exist_ok=True)
            stamp = beijing_stamp(timespec="%Y%m%d-%H%M%S")
            shutil.copy2(job_finder.DEFAULT_PROFILE, backup_dir / f"profile-before-save-{stamp}.json")
        job_finder.write_json(job_finder.DEFAULT_PROFILE, profile)
        message = "个人画像已保存，正在重新生成当前报告"
        report_message = ""
        input_path = OUTPUT_DIR / "jobs_raw.json"
        if input_path.is_file():
            args = _build_job_arguments("")
            args.url = None
            args.input = input_path
            args.analyze_only = True
            try:
                job_finder.run(args)
                report_message = "，岗位评分与推荐理由已更新"
            except Exception as exc:
                report_message = f"，但报告重算未完成：{sanitize_text(str(exc))}"
        return profile, None, message + report_message
    except (OSError, TypeError, ValueError) as exc:
        return None, f"画像保存失败：{sanitize_text(str(exc))}", None


def find_report() -> Path | None:
    """优先返回正式 output，缺失时返回本地 QA 中最新的报告。"""

    report = _output_report()
    if report.is_file():
        return report
    candidates = list((ROOT / "qa" / "live").glob("*/report.html"))
    return max(candidates, key=lambda path: path.stat().st_mtime) if candidates else None


class ReportRequestHandler(SimpleHTTPRequestHandler):
    """Serve output and accept guarded local analysis/history operations."""

    server_version = "JobFinderViewer/2.0"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=str(OUTPUT_DIR), **kwargs)

    def log_message(self, format: str, *args) -> None:
        return

    def end_headers(self) -> None:
        """Prevent the desktop viewer from reusing an outdated report page."""

        self.send_header(
            "Cache-Control",
            "no-store, no-cache, must-revalidate, max-age=0",
        )
        self.send_header("Pragma", "no-cache")
        self.send_header("Expires", "0")
        super().end_headers()

    def _json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        path = urlsplit(self.path).path
        if path == "/api/health":
            self._json(
                200,
                {
                    "product": "job-finder-results",
                    "ok": True,
                    "api_version": 2,
                    "capabilities": [
                        "analysis-start",
                        "history-delete",
                        "profile-local",
                        "beijing-time",
                    ],
                },
            )
            return
        if path == "/api/analysis/status":
            self._json(200, {"ok": True, **ANALYSIS_TASK.snapshot()})
            return
        if path == "/api/profile":
            profile = _load_local_profile()
            self._json(200, {"ok": True, "profile": profile, "summary": _profile_summary(profile)})
            return
        if path == "/":
            self.send_response(302)
            self.send_header("Location", "/report.html")
            self.end_headers()
            return
        super().do_GET()

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if path == "/api/profile":
            if self.headers.get("X-Job-Finder") != "profile-save":
                self._json(403, {"ok": False, "message": "画像保存请求校验失败"})
                return
            try:
                length = int(self.headers.get("Content-Length") or "0")
            except ValueError:
                self._json(400, {"ok": False, "message": "请求长度无效"})
                return
            if length <= 0 or length > MAX_PROFILE_BYTES:
                self._json(413, {"ok": False, "message": "画像内容过大或为空"})
                return
            try:
                body = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._json(400, {"ok": False, "message": "画像内容不是有效 JSON"})
                return
            profile, error, message = _save_local_profile(body.get("profile") if isinstance(body, dict) else None)
            if error:
                self._json(400, {"ok": False, "message": error})
                return
            self._json(200, {"ok": True, "message": message, "profile": profile, "summary": _profile_summary(profile or {})})
            return
        if path != "/api/analysis":
            self._json(404, {"ok": False, "message": "接口不存在"})
            return
        if self.headers.get("X-Job-Finder") != "analysis-start":
            self._json(403, {"ok": False, "message": "启动请求校验失败"})
            return
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            self._json(400, {"ok": False, "message": "请求长度无效"})
            return
        if length <= 0 or length > MAX_REQUEST_BYTES:
            self._json(413, {"ok": False, "message": "请求内容过大或为空"})
            return
        try:
            payload = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            self._json(400, {"ok": False, "message": "请求内容不是有效 JSON"})
            return
        if not isinstance(payload, dict):
            self._json(400, {"ok": False, "message": "请求内容格式无效"})
            return
        url, error = _validate_analysis_url(payload.get("url"))
        if error:
            self._json(400, {"ok": False, "message": error})
            return
        started, state = ANALYSIS_TASK.start(url)
        self._json(
            202 if started else 409,
            {
                "ok": started,
                "message": (
                    "分析任务已启动"
                    if started
                    else "已有分析任务正在运行，请等待完成"
                ),
                **state,
            },
        )

    def do_DELETE(self) -> None:
        path = urlsplit(self.path).path
        match = re.fullmatch(r"/api/history/([^/]+)", path)
        if not match:
            self._json(404, {"ok": False, "message": "接口不存在"})
            return
        if self.headers.get("X-Job-Finder") != "history-delete":
            self._json(403, {"ok": False, "message": "删除请求校验失败"})
            return

        key = unquote(match.group(1))
        try:
            from exporters.history_exporter import delete_history_snapshot
            from main import _exclusive_output_run

            with _exclusive_output_run(OUTPUT_DIR):
                result = delete_history_snapshot(
                    OUTPUT_DIR,
                    key,
                    template_path=REPORT_TEMPLATE,
                )
        except (OSError, RuntimeError, ValueError) as exc:
            self._json(409, {"ok": False, "message": str(exc)})
            return

        self._json(
            200,
            {
                "ok": True,
                "message": (
                    "历史记录已经删除，无需重复操作"
                    if result.get("already_deleted")
                    else "历史记录已移出列表，可从 history_trash 恢复"
                ),
                "redirect": "/report.html",
                **result,
            },
        )


def _health_ok(port: int = VIEWER_PORT) -> bool:
    try:
        with urllib.request.urlopen(
            f"http://{VIEWER_HOST}:{port}/api/health",
            timeout=1,
        ) as response:
            payload = json.load(response)
        return (
            payload.get("product") == "job-finder-results"
            and "analysis-start" in payload.get("capabilities", [])
            and "profile-local" in payload.get("capabilities", [])
            and "beijing-time" in payload.get("capabilities", [])
        )
    except (OSError, ValueError, urllib.error.URLError):
        return False


def _report_url(port: int = VIEWER_PORT) -> str:
    try:
        report_version = _output_report().stat().st_mtime_ns
    except OSError:
        report_version = time.time_ns()
    return (
        f"http://{VIEWER_HOST}:{port}/report.html"
        f"?v={report_version}&local=1"
    )


def _create_local_server() -> ExclusiveThreadingHTTPServer:
    try:
        return ExclusiveThreadingHTTPServer(
            (VIEWER_HOST, VIEWER_PORT),
            ReportRequestHandler,
        )
    except OSError:
        return ExclusiveThreadingHTTPServer(
            (VIEWER_HOST, 0),
            ReportRequestHandler,
        )


def _ensure_background_server() -> str:
    global _SERVER, _SERVER_THREAD

    if _SERVER is not None:
        return _report_url(int(_SERVER.server_address[1]))
    if _health_ok():
        return _report_url()

    server = _create_local_server()
    thread = threading.Thread(
        target=server.serve_forever,
        name="job-finder-results-server",
        daemon=True,
    )
    thread.start()
    _SERVER = server
    _SERVER_THREAD = thread
    return _report_url(int(server.server_address[1]))


def open_report(*, show_dialog: bool = False) -> bool:
    try:
        report = ensure_report()
    except (OSError, ValueError) as exc:
        if show_dialog:
            messagebox.showerror("无法准备本机网页", str(exc))
        return False
    try:
        if report.resolve() == _output_report().resolve():
            webbrowser.open(_ensure_background_server())
        elif os.name == "nt":
            os.startfile(report)  # type: ignore[attr-defined]
        else:
            webbrowser.open(report.as_uri())
    except OSError as exc:
        if show_dialog:
            messagebox.showerror("无法打开报告", str(exc))
        return False
    return True


def main() -> int:
    if "--check" in sys.argv:
        report = find_report()
        print(f"results viewer check passed: {report or 'no report yet'}")
        return 0
    try:
        report = ensure_report()
    except (OSError, ValueError) as exc:
        root = Tk()
        root.withdraw()
        try:
            messagebox.showerror("无法准备本机网页", str(exc))
        finally:
            root.destroy()
        return 1
    if report.resolve() != _output_report().resolve():
        return 0 if open_report(show_dialog=True) else 1

    if _health_ok():
        webbrowser.open(_report_url())
        return 0

    server = _create_local_server()
    webbrowser.open(_report_url(int(server.server_address[1])))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
