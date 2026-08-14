# JobFitRadar（求职推荐器）

一个本地运行、规则透明的校招岗位采集与匹配工具。输入公开招聘页面 URL，JobFitRadar 会识别招聘系统、低频采集岗位、筛选目标毕业年份，并根据你的本地画像生成可解释的岗位排名、Excel 和离线 HTML 报告。

项目不调用在线大模型 API；岗位评分由可审查的 JSON 规则完成。个人画像、浏览器状态和采集结果默认只保存在本机，不进入 Git。当前 GitHub 开源版采用 MIT License，**无需激活码、账号登录或许可证服务器**。

适合希望批量整理校招岗位、对投递顺序做可解释初筛，并且不想上传个人画像的求职者。它不是招聘方的录用判断工具，也不承诺覆盖需要登录、验证码或非公开接口的数据源。

## 核心能力

- 自动识别飞书招聘、Moka、北森以及常见海外 ATS；
- 专用适配器失败时，使用 Playwright 浏览器从公开页面进行通用采集；
- 支持分页、去重、失败重试、断点续传和采集数量对账；
- 按毕业年份和招聘类型筛选正式校招，排除明确的实习岗位；
- 综合岗位职责、任职要求、城市、职能和学历要求进行可解释评分；
- 输出 JSON、CSV、Excel 和完全离线的交互式 HTML 报告；
- 报告内提供与商业客户端一致的个人画像、启动分析、岗位详情、筛选排序、分析记录和采集对账页面；
- 分析记录与排序使用支持鼠标、方向键、Enter、Escape 的统一自定义下拉组件；
- 分析任务、历史快照、备份与归档统一使用北京时间（UTC+8），界面时间会明确标注“北京时间”；
- 个人画像支持手动编辑，以及“复制提示词 → 第三方 AI 生成 JSON → 本地校验预览 → 导入编辑表单”的辅助录入流程；
- 个人画像保存到本机后，会重新生成当前报告并让自定义加分项、风险项参与评分理由；
- 对日志、URL 和查询参数中的常见敏感字段进行脱敏。

## 版本定位

开源版与商业客户端使用同一套界面骨架和组件语言：深色侧栏、顶部分析记录、岗位筛选工具栏、数据表格、独立岗位详情页、状态颜色与响应式断点保持一致。但它们不是同一个产品包，功能边界保持独立。

| 项目 | GitHub 开源版 | 商业客户端 |
|---|---|---|
| 运行方式 | Python 命令行与本地结果查看器 | 独立桌面客户端 |
| 岗位采集与本地评分 | 支持 | 支持 |
| 离线 HTML / Excel 导出 | 支持 | 以对应发行说明为准 |
| 激活、试用、设备绑定 | **没有，不需要授权** | 可能包含商业授权流程 |
| 商店或付费功能 | 不包含 | 可能按商业版本提供 |

本仓库不会随安装命令下载商业客户端，也不连接商业版许可证服务。

## 界面预览

以下截图使用虚构公司和脱敏岗位数据生成，不包含个人画像或真实采集结果。

### 优先岗位总览

![JobFitRadar 优先岗位总览](docs/images/report-overview.png)

### 岗位详情与评分证据

![JobFitRadar 岗位详情与评分证据](docs/images/job-details.png)

### 移动端报告

![JobFitRadar 移动端优先岗位界面](docs/images/mobile-overview.png)

### 分析记录、个人画像与启动分析

![JobFitRadar 分析记录自定义下拉](docs/images/history-dropdown.png)

![JobFitRadar 个人画像概览](docs/images/profile.png)

![JobFitRadar AI 提示词与 JSON 导入](docs/images/profile-import.png)

![JobFitRadar 启动分析页](docs/images/start-analysis.png)

## 工作流程

```text
招聘 URL
   ↓
来源识别 → 专用适配器 → 通用浏览器兜底
   ↓
分页采集 → 去重/断点 → 校招年份筛选
   ↓
字段规范化 → 本地规则评分
   ↓
JSON / CSV / Excel / 离线 HTML
```

## 快速开始

要求 Python 3.11 或更高版本。Windows PowerShell 示例：

```powershell
git clone https://github.com/spriteyyds-ui/JobFitRadar.git
cd JobFitRadar

python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium

Copy-Item config\user_profile.example.json config\user_profile.json
```

如果系统只提供 `python3` 或 Windows Python Launcher，可以将第一条命令分别替换为 `python3 -m venv .venv` 或 `py -m venv .venv`。

复制画像模板后，先编辑 `config/user_profile.json` 中的毕业年份、目标方向、技能和城市偏好。这个文件已被 `.gitignore` 排除，不会被意外提交。

运行一次完整分析：

```powershell
.\.venv\Scripts\python.exe -X utf8 main.py --url "完整招聘 URL"
```

完成后打开 `output/report.html`，或启动本地结果查看器：

```powershell
.\.venv\Scripts\python.exe -X utf8 results_viewer.py
```

浏览器打开的是本机页面。HTML 报告内嵌样式与数据，不加载外部脚本、字体或 CDN，因此也可以直接复制到另一台电脑离线查看。

在新版查看器中，侧栏的“个人画像”提供画像概览、AI 辅助导入、手动编辑和匹配设置。可以维护毕业年份、目标岗位、求职方向、分层技能、项目与工作经历、城市和行业偏好、拒绝项以及自定义加分/风险项。点击“保存并重新评分”后，画像写回 `config/user_profile.json`，结构化旧字段会继续保留，岗位评分、推荐理由和风险提示会随当前报告刷新。直接双击 HTML 时仍可离线查看，但需要通过“查看分析结果”快捷方式打开本机服务才能保存画像和启动新分析。

“AI 辅助导入”页会提供一份可复制的画像提取提示词。将提示词和简历交给你自行选择的第三方 AI 后，可以粘贴或上传其生成的 `.json` 文件；查看器会在浏览器本地完成大小限制、格式校验和结构化预览，再把结果填入手动编辑表单供你复核。导入不会自动覆盖正式画像，只有再次点击“保存并重新评分”才会写入本机文件。JobFitRadar 不会代替你把简历发送给第三方服务；是否上传以及使用哪项服务由你决定。

## 命令行用法

```powershell
# 采集、筛选、评分并导出
python main.py --url "完整招聘 URL"

# 只采集和规范化
python main.py --url "完整招聘 URL" --crawl-only

# 分析已有岗位 JSON
python main.py --input output\jobs_raw.json --analyze-only

# 使用指定画像或评分规则
python main.py --url "完整招聘 URL" `
  --profile path\to\profile.json `
  --rules path\to\scoring_rules.json

# 强制使用浏览器兜底
python main.py --url "完整招聘 URL" --browser-mode
```

查看完整参数：

```powershell
python main.py --help
```

## 支持的数据源

项目内置以下来源的识别或适配能力：

- 国内招聘系统：飞书招聘、Moka、北森；
- 国内站点解析器：百度、字节跳动、腾讯、网易、京东、宇树科技等；
- 常见 ATS：Greenhouse、Ashby、Lever、SmartRecruiters、Recruitee、Breezy、BambooHR、Personio、Workday；
- 未知 HTTPS 招聘站点：尝试从公开 XHR/Fetch 响应、SSR 数据、JSON-LD `JobPosting` 或同域岗位链接中识别岗位。

招聘网站接口会变化，通用模式也无法保证兼容所有站点。需要登录、出现验证码、没有公开结构化岗位数据或无法由正常网页交互触发的数据源会明确失败，不会尝试绕过访问控制。

## 配置

### 个人画像

公开模板位于 `config/user_profile.example.json`。实际使用的 `config/user_profile.json` 只保存在本地，主要字段包括：

- `education.graduation_year`：目标校招毕业年份；
- `career_goal.primary_directions`：重点岗位方向；
- `career_goal.preferred_locations`：城市偏好，留空表示不加城市权重；
- `technical_skills`：按熟练度分层的技能；
- `avoid_roles`：希望降低优先级的岗位类型。

### 评分规则

`config/scoring_rules.json` 包含方向、技能、经历、学历、成长价值和硬性门槛等评分规则。规则可直接审查和修改，不依赖黑盒模型。

默认总分为 100 分：

| 维度 | 分值 | 主要依据 |
|---|---:|---|
| 方向匹配 | 30 | 目标岗位方向与岗位职责关键词 |
| 技术能力 | 25 | 技能、工具链及同义词匹配 |
| 实际经历 | 20 | 项目主题与岗位任务的可迁移程度 |
| 学历专业 | 10 | 学历、专业及明确门槛 |
| 发展价值 | 10 | 岗位成长性与目标方向的长期价值 |
| 硬性门槛 | 5 | 必须条件、强约束与风险提示 |

默认推荐等级为：90 分及以上“强烈推荐”、80–89 分“重点推荐”、70–79 分“可以投递”、60–69 分“谨慎投递”。你可以修改权重、阈值和关键词，报告会同时展示各维度得分、匹配优势、能力缺口与硬性风险。

## 输出目录

默认输出到 `output/`：

| 文件 | 内容 |
|---|---|
| `jobs_all_raw.json` | 采集到的全部原始岗位 |
| `jobs_raw.json` | 校招筛选后的原始岗位 |
| `jobs_normalized.json` | 统一字段后的岗位 |
| `jobs_ranked.csv` | 按匹配度排序的 CSV |
| `jobs_ranked.xlsx` | 含分项得分和链接的 Excel |
| `report.html` | 离线交互报告 |
| `crawl_summary.json` | 服务端数量、去重、筛选和失败页对账 |
| `raw_pages/` | 用于断点续传的逐页响应 |
| `history/` | 按招聘入口保存的历史报告 |

`output/` 已被 Git 忽略。请不要把真实岗位数据、个人画像或浏览器用户目录提交到公开仓库。

## 常见问题

### 找不到 `python` 命令

Windows 可以尝试 `py -m venv .venv`；macOS 或 Linux 可以尝试 `python3 -m venv .venv`。后续命令也要使用相同解释器创建的虚拟环境。

### 浏览器采集无法启动

确认已经执行：

```powershell
.\.venv\Scripts\python.exe -m playwright install chromium
```

在 Linux 上如仍提示缺少系统依赖，请参考 Playwright 当前平台的安装提示补齐依赖。项目不会尝试绕过登录或验证码。

### 没有筛选出岗位

先查看 `output/crawl_summary.json`，确认实际采集数、目标毕业年份、实习排除数和失败页；再检查 `config/user_profile.json` 中的 `education.graduation_year`。年份无法确定的岗位会进入“待确认”，不会静默当作正式目标岗位。

### 分数与预期不一致

查看 HTML 报告中的分项证据，并调整 `config/user_profile.json` 或 `config/scoring_rules.json`。分数只用于安排人工核对和投递优先级，不代表录用概率。

## 开发与测试

安装开发依赖：

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
```

运行检查：

```powershell
.\.venv\Scripts\python.exe -X utf8 -m pytest -q
.\.venv\Scripts\python.exe -X utf8 launcher.py --check
.\.venv\Scripts\python.exe -X utf8 results_viewer.py --check
.\.venv\Scripts\python.exe -m pip check
```

目录职责：

```text
crawler/     来源识别、采集、分页、断点与安全处理
parsers/     继承及扩展的数据源解析器
matcher/     本地规则评分
exporters/   JSON、CSV、Excel、HTML 与历史报告
config/      公开评分规则和脱敏画像模板
templates/   离线报告模板
tests/       离线单元与集成测试
```

贡献新来源或修复适配器前，请先阅读 [CONTRIBUTING.md](CONTRIBUTING.md)。

## 安全与使用边界

- 只处理用户提供的公开招聘入口，保持低频访问；
- 不保存或打印 Cookie，不逆向站点签名，不绕过验证码；
- 常见 token、session、signature、csrf 和 cookie 参数会在日志中脱敏；
- 浏览器捕获的翻页请求上下文只保留在当前进程内存中；
- 采集结果仅用于个人求职研究，请遵守目标网站条款和适用法律；
- 报告中的评分是辅助判断，不代表招聘方结论。

安全问题请参阅 [SECURITY.md](SECURITY.md)。

## 授权与版本说明

GitHub 仓库中的开源版本不需要激活码、许可证服务器、设备绑定或账户登录。安装依赖、创建本地画像后即可运行。仓库采用 MIT License；许可证说明的是代码使用权，不是付费授权机制。

其他目录或发行包中若存在带试用、激活或商业授权功能的客户端，它们不属于本仓库当前 `main` 分支，也不会随上述安装命令下载。

## 上游与许可

本项目基于 [Hiring-Radar](https://github.com/simonlin1212/Hiring-Radar) 的 MIT 许可代码继续开发，保留其多招聘系统适配思路，并增加完整 URL 识别、浏览器兜底、校招筛选、断点保存、个人画像评分和离线报告。

代码采用 [MIT License](LICENSE)。招聘数据及页面内容归对应网站和发布企业所有。
