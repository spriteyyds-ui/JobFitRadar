# 贡献指南

感谢你帮助改进 JobFitRadar。项目优先接受可复现、低频访问公开页面、带脱敏测试数据的修复。

## 开发环境

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
Copy-Item config\user_profile.example.json config\user_profile.json
```

浏览器采集相关的本地调试还需要：

```powershell
.\.venv\Scripts\python.exe -m playwright install chromium
```

## 提交新数据源

优先在现有架构内扩展：

- 同一招聘系统的新公司入口：更新 `parsers/companies.seed` 或对应来源注册表；
- 已知招聘系统的新协议：修改 `crawler/site_adapters.py` 或对应解析器；
- 独立站点：在 `parsers/` 添加解析器，并在来源路由中注册；
- 通用站点能力：修改 `crawler/generic_browser.py`，同时补充脱敏 fixture 和测试。

解析结果至少应提供岗位标题；建议同时提供公司、城市、部门、职责、要求、岗位链接和稳定 ID。不要把真实 Cookie、token、签名、简历或未脱敏响应提交到仓库。

## 质量要求

提交前运行：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -q
.\.venv\Scripts\python.exe -X utf8 launcher.py --check
.\.venv\Scripts\python.exe -X utf8 results_viewer.py --check
.\.venv\Scripts\python.exe -m pip check
```

新增功能应包含覆盖正常路径和失败路径的测试。涉及真实网站的人工验证，请只在 Issue 或 Pull Request 中记录脱敏后的数量、错误类型和复现步骤，不要提交采集结果。

## 合规要求

- 只使用无需登录、用户正常浏览时可见的公开岗位信息；
- 不绕过验证码、访问控制、签名或频率限制；
- 保持低频请求，并尊重目标网站条款；
- 日志和异常信息必须经过现有脱敏函数处理；
- 不增加保存或打印浏览器 Cookie 的代码。

安全漏洞请按 [SECURITY.md](SECURITY.md) 私下报告。
