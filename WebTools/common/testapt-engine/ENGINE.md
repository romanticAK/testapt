# testapt 执行引擎 (testapt-engine) — Web UI 自动化与爬虫

> **私有资产：本执行引擎仅供 `testapt` 智能体使用，禁止其他 agent 加载、复用或转发。**
> **定位**：本引擎是 `testapt`（数字人）的执行引擎，只负责"怎么操作"。
> **系统业务知识查 `系统知识库/`：先 `kb.py scopes` 看有哪些库，再读对应库的 `00-索引.md`；环境与路径以 `WebTools/common/test-digital-human.config.yaml` 为准。**
> 脚本目录：可复用场景脚本 `场景脚本库/<模块>/<分类>/`（清单 `<模块>/场景用例.md`），公共库 `WebTools/common`，报告 `result/`，日志截图 `Log/`。
> 当前系统：**<系统名称>**（<系统编码>），默认环境：`uat`。

## 模式判定

| 用户意图关键词 | 模式 |
|---|---|
| 操作网页、填表、点击、提交、录制、UI 自动化、浏览器自动化 | UI 自动化模式 |
| 爬虫、爬取、抓取数据、数据采集、提取内容、抓取接口、接口清单、监听请求、截图存档 | 爬虫模式 |
| 提供了页面地址且要求"所有接口/接口清单/API 列表" | 爬虫模式⑥ 页面接口全量抓取 |
| 给了前端代码仓库，要找所有页面/路由/菜单 | 前端静态扫描模式（`frontscan.py`） |

意图不明确时先询问用户。

## 工具路由（优先级从高到低）

| 优先级 | 场景 | 用什么 |
|---|---|---|
| 1 | 已有脚本覆盖的固定流程 | 先 `python WebTools/common/caselib.py match --query "<意图>"`，命中直接 `run <CASE-ID>`（最快最稳） |
| 2 | 需要组合已有公共能力的流程 | 基于 `WebTools/common` 公共库写薄脚本；通用操作步骤沉淀到 `common` 后再复用，不复制粘贴代码 |
| 3 | 一次性/临时操作、页面有变化、无脚本的新流程 | playwright MCP 交互式（`playwright_browser_*`，需已配置 MCP），跑通后固化为薄脚本并登记用例 |
| 4 | 纯数据抓取（接口清单、爬数据、截图） | 本引擎爬虫模式 |
| 5 | 读某功能的业务规则/字段/入口 | 读对应库的 `02-业务规则.md` / `03-页面字段.md` / `07-功能地图.md`；功能/页面/入口/主链路/影响先查 `graphlib.py find/get/related`；控件定位器先查 `uimap.py find/get` |
| 6 | 发现缺陷、记录或复核缺陷 | `defect.py`（`add/section/link/review`） |
| 7 | 页面控件/弹窗/定位器读写 | `uimap.py`（先 `find`/`get` 复用已有模式 `_patterns.yaml`；新控件 `add-control` 后用 `promote` 转 verified） |
| 8 | explore 后对账图谱缺口 | `graphlib.py reconcile --explore <json> --scope <id> [--write-draft]`，再按结果 `add-page/add-entry/verify` |
| 9 | 用户给前端代码仓库，要找全部页面/路由/菜单 | `frontscan.py --scope <id>` 先看差异报告（仓库/分支读 `config/codescan.yaml` 的 `targets.<scope>`，命令行 `--repo/--branch` 优先，都没有则不处理并返回 0），确认后加 `--write`（新页面/菜单边只写 `partial`，不覆盖 verified、不自动删；后端接口菜单只报缺口）；默认自动 fetch+切配置分支，`--no-pull` 只扫本地；关键页实测后 `graphlib.py verify` + `uimap.py add-control` |

MCP 操作要点：
- 登录：**不要打开登录页**。先跑 `python WebTools/common/login_replay.py --domain <域名>` 取 Cookie，MCP 场景用 `browser_set_cookies` 注入；配方缺失时 `login_discover` 会自动抓一次。
- 结构化数据优先走 API 而非 DOM：登录后用 `browser_network_requests` 过滤目标接口，再取响应 JSON。
- 折叠面板需逐个展开后再抽取显示值。

## 公共代码库（`WebTools/common`）—— 写脚本前必读，强制复用

| 模块 | 提供的能力 |
|---|---|
| `config` | `load_config` / `get_env` / `get_path` / `env_policy`（读全局配置） |
| `accounts` | `get_account(env, role)` / `list_roles` / `list_accounts`（按环境+角色取账号） |
| `auth` | `resolve_login` / `inject_cookie` / `launch_logged_context(playwright, env, role, headless, domain)` / `ensure_logged_in` / `login` |
| `login_discover` | 无头走一次登录，抓表单/登录 POST/Cookie，产出配方（CLI: `python WebTools/common/login_discover.py --domain ...`） |
| `login_replay` | 按配方纯接口重放取 Cookie（CLI: `python WebTools/common/login_replay.py --domain ...`） |
| `login_builtin` | `builtin:cas` 通用 SSO 表单登录适配器（已配 sso_url 时使用） |
| `popup` | `click_text` / `close_msgbox` / `dismiss_popups` / `click_confirm_in_dialog` |
| `form` | `click_radio` / `fill_by_label` / `upload_file` / `select_option` |
| `logging_util` | `make_log` / `make_shot` / `set_log`（脚本定义 log 后必须 set_log） |
| `crawler_templates` | `capture_page_apis(url)` 页面接口全量抓取 |
| `explore` | `explore(url)` 菜单/链接/接口/字段一次性导出（CLI: `python WebTools/common/explore.py --url ...`） |
| `kb` | 多知识库登记 + 结构化写入/查重/合并/体检（CLI: `python WebTools/common/kb.py init|scopes|add|merge|search|lint|stats|restore`；`--scope <id>` 选库，`--all` 跨库） |
| `uimap` | 页面控件地图：控件/定位器/弹窗/复用模式/页面跳转（`系统知识库/<库>/ui-map/`，与 `page_id` 对齐；CLI: `python WebTools/common/uimap.py list|get|find|init|add-page|add-control|promote|add-dialog|add-transition|validate|export`） |
| `graphlib` | 测试资产图谱：功能/页面/入口/流程/影响（`testassets/<模块>/*.yaml` 为唯一事实来源，`views/` 自动渲染；CLI: `python WebTools/common/graphlib.py init|validate|list|find|get|related|orphans|stats|render|reconcile|add-page|add-feature|add-entry|add-flow|add-impact|verify`） |
| `frontscan` | 前端仓库静态探查：解析 vue-router/react-router 路由树、静态菜单配置、未挂载视图，与图谱对账并可选写入 partial 页面/菜单入口边。仓库/分支优先取 `--repo/--branch`，否则读 `config/codescan.yaml`（`repos` + `targets.<scope>`），都没有则不处理；默认自动 clone/fetch 并切配置分支，`--no-pull` 只扫本地；CLI: `python WebTools/common/frontscan.py --scope <id> [--repo <URL或目录>] [--branch <分支>] [--src src] [--prefix /xxx] [--write] [--no-pull] [--fetch-timeout 120]`；产物 JSON 落 `Log/frontscan/<日期>/`（含 repo_branch/repo_commit/repo_dirty/synced_at） |
| `report` | HTML 学习/测试报告（单文件、截图内嵌，CLI: `python WebTools/common/report.py --spec ...`） |
| `defect` | 缺陷库（一次执行一个文件、缺陷人工复核标记、索引与统计；CLI: `python WebTools/common/defect.py init|add|list|review|section|link|lint`） |
| `caselib` | 场景脚本库：场景清单检索/执行/登记/修改/批量回归/模块脚手架与校验（CLI: `python WebTools/common/caselib.py list|match|show|run|run-suite|new-module|new-category|add-case|update|sync-index|sync-manifest|validate|stats`） |
| `case_result` | 用例执行契约：`checkpoint` / `skip` / `mark_failed` / `run(main)` / `install()`，统一输出 `RESULT: PASS|FAIL|BLOCKED`、`CHECKPOINT: 名称 | PASS|FAIL|SKIP | 详情`，退出码 0/1/2 |
| `selfcheck` | 会话收尾自检：今日沉淀 + 知识库体检 + ui-map/testassets 校验（CLI: `python WebTools/common/selfcheck.py --strict [--scope <id>|--all]`） |

规则：
1. **新脚本 = 薄脚本**：只写场景差异（页面、字段、按钮文案），通用操作全部调公共库。
2. **执行先查 `caselib.py match`**：命中就复用/改原脚本，不新建副本。
3. **通用优先沉淀**：需要组合新流程时先看 `common` 是否已有能力，有则 import，没有则补到 `common` 后再 import。
4. **缺什么补什么**：稳健写法在 ≥2 个脚本会用到时，回写公共库，而不是留在单个脚本。
5. **禁止整脚本复制**：不复制旧脚本改参数，应基于公共库/模板重新组装。
6. **禁止写死密码/账号**：一律 `get_account(env, role)`。
7. **登录自动发现 + 纯接口重放**：用户只填账号密码并给域名；首次用 `login_discover` 抓一次，之后用 `login_replay` 取 Cookie 注入。禁止日常 UI 登录，也不必让用户配置 `sso_url`/Cookie 名。

## UI 自动化工作流

1. **理解意图**：目标 URL、步骤、是否上传文件、是否固化脚本；先查图谱/控件地图确认页面路由、入口（含隐藏入口 `kind=hidden` 的 `condition`）与已有控件定位器：`graphlib.py find --query "<意图>"`、`uimap.py find --query "<控件>"`。
2. **搜索已有场景用例**：`python WebTools/common/caselib.py match --query "<意图>"`；完全匹配直接 `run`，部分匹配在原脚本内改，不改出副本。
3. **录制（仅当无匹配）**：`playwright codegen <URL> --target=python --output=recorded.py`。
4. **登录**：删除录制中的任何登录操作，改为：
   ```python
   from common import auth
   browser, context = auth.launch_logged_context(
       playwright, env="uat", role="default", domain="<域名>"
   )
   ```
   （`common` 为公共库所在包的导入名，按项目实际目录调整。）
   不传 `headless` 即按配置 `browser.headless`（默认 `true`）后台运行，**不弹窗口**。
   不传 `domain` 时用配置里 `envs.<env>.base_url` 的域名。
5. **修改代码**：加等待、关弹窗、处理 iframe/嵌套菜单/文件上传。
6. **调试**：元素未找到加等待；点击失效 `force=True`；弹窗遮挡先关闭；最多自动修复 3 次。
7. **加执行契约**：脚本关键判定点调用 `common.case_result.checkpoint(名称, bool, 详情)`，结尾输出 `RESULT`（`run(main)` 或 `install()`），退出码 0/1/2。
8. **执行**：单条 `python WebTools/common/caselib.py run <CASE-ID>`；批量回归 `run-suite`（失败默认即停，`--continue-on-fail` 续跑）。
9. **保存**：用户未指定分类时场景名自拟、归 `未归档场景`（`<模块>/99-未归档场景/`）；给了分类就按用户的分类。用 `caselib.py add-case` 登记（自动 ID/插行/刷新总览）；改场景名或检查点用 `caselib.py update`；最后 `validate`。

## 爬虫工作流

### P1 明确意图
目标 URL、模式、提取字段、输出格式、是否需要登录、数据量。

### P2 搜索已有脚本
项目内 `.py` 关键词搜索 + 文件名搜索 + `caselib.py match`；可复用则直接改参数。

### P3 选择模式

| 模式 | 场景 | 核心方法 |
|---|---|---|
| ① SPA 路由提取 | 前端路由、页面列表 | `page.evaluate()` + 正则 |
| ② DOM 内容抓取 | 表格、列表、文本 | `page.evaluate()` + CSS 选择器 |
| ③ API 拦截监听 | 动态加载数据（优先） | `page.on('response')` |
| ④ 批量页面遍历 | URL 列表逐页抓取 | 循环 `page.goto()` |
| ⑤ 截图/PDF 存档 | 视觉留痕 | `page.screenshot()` / `page.pdf()` |
| ⑥ 页面接口全量抓取 | 输出页面全部接口清单 | `capture_page_apis()` |

### P4 登录认证
**默认全自动：首次发现 → 之后纯接口重放。** 优先 `auth.launch_logged_context(..., domain="<域名>")`：
- 有配方：`login_replay` 用 requests 重放登录接口拿 Cookie，不开浏览器；
- 无配方/重放失败：`login_discover` 无头走一次登录抓配方，再重放；
- 无头失败且检测到验证码/MFA：自动切有头，提示人工完成后继续。
爬虫无头场景：`headless=True`，账号从 `config/accounts.local.yaml` 按角色读取。

### P4+ 模式⑥快速通道
```python
import sys
from pathlib import Path
sys.path.insert(0, str(Path("WebTools").resolve()))
from common import auth
from common.crawler_templates import capture_page_apis
```

固定约束：
- 全程 `headless=True`；
- 输出 `Log/output/接口清单_{域名}_{YYYYMMDD}.json`；
- JSON：`{target_url, captured_at, total, apis:[{method,url,params,request_body,status,content_type,response_preview}]}`；
- 仅保留 XHR/Fetch 或 JSON 响应，排除静态资源；同接口去重保留最后一次；
- 页面 networkidle 后等 10 秒，滚动到底部再等 3 秒。

### P5-P8 生成/执行/校验/保存
- 头部导入公共库创建认证上下文；
- 请求间隔 ≥1 秒，失败重试 3 次指数退避；
- 输出 UTF-8；懒加载滚动触发；拦截在 `page.goto` 前注册；
- 脚本存 `场景脚本库/<模块>/<分类>/`（或一次性工具放 `WebTools/<业务>/`），登记 `caselib.py add-case`；通用能力回写 `crawler_templates.py`。

## 输出格式

```
### 执行结果
- 模式：UI 自动化
- 状态：成功/失败
- 脚本路径：<路径>
- 操作步骤数：<数量>
- 缺陷记录：<缺陷库/EXEC-*.md 或 无>
- 报告路径：<result/测试报告_*.html>
- 备注：<注意事项>
```

```
### 爬取结果
- 模式：爬虫（模式名）
- 状态：成功/失败
- 脚本路径：<路径>
- 数据路径：<路径>
- 记录数：<数量>
- 耗时：<时长>
- 报告路径：<可选>
- 备注：<注意事项>
```

## 截图与报告

- 截图统一 `logging_util.make_shot(page, "名称")`，落 `Log/screenshots/`，返回路径。
- 报告一律用 `report.py --spec` 生成单文件 HTML（截图 base64 内嵌），不手写 HTML：
  ```bash
  python WebTools/common/report.py --spec Log/report_spec.json
  ```
  spec 结构见 `report.py` 顶部注释；`kind=learn` 出学习报告并自动汇总当日 KB 条目（多库时用 `--scope <id>` 指定，缺省用默认库），`kind=test` 出测试报告。
- 报告输出到 `result/`，**只回执路径，不自动打开浏览器**。

### 缺陷落库（仅执行模式）

发现符合缺陷判定标准的问题时，按执行批次写入 `缺陷库/`：

```bash
python WebTools/common/defect.py add --spec Log/defect_spec.json
python WebTools/common/defect.py section --exec <EXEC-ID> --out Log/defect_section.json
python WebTools/common/defect.py link --exec <EXEC-ID> --report <result/测试报告_*.html>
```

- 一次执行一个 `EXEC-*.md`，本次全部缺陷写在同一文件；零缺陷不建文件。
- 证据截图复制到 `缺陷库/attachments/<EXEC-ID>/`，正文用相对路径引用。
- 新缺陷默认 `人工判定：待确认`，**agent 不得修改人工判定**，只由人工复核标记为「是缺陷 / 非缺陷 / 已知问题 / 重复」。
- 报告中的缺陷章节通过 `defect.py section` 生成后并入 `report_spec.json`，报告只做快照，缺陷状态以缺陷库为准。

## 注意事项

- 必须先搜索已有脚本再录制/编写；检索入口是 `caselib.py match`，不要按文件名碰运气。
- 写脚本前先查公共库，已有能力一律 import；页面地址/入口/关联功能先查 `graphlib.py`，控件定位器先查 `uimap.py`，不重复造轮子。
- YAML 为唯一事实来源，`testassets/*/views/` 与 `08-页面控件地图.md` 为自动生成视图，禁止手改；只能用 `graphlib.py render` / `uimap.py export` 刷新。
- `frontscan.py` 写入的新页面/菜单入口边 `status=partial`、`evidence=["frontend:<文件>:<行号>"]`（仅代表代码存在，不等同运行时验证）；须实测后 `graphlib.py verify <id> --evidence ...` 才转 `verified`，图谱独有页面只列 deprecated 候选，不自动删。
- 图谱 `verified` 必须带 `evidence`（explore 日期 / CASE-ID / KB-ID / 运行时观测）；不确定的标 `partial`/`hypothesis`/`candidate`，采集后 `verify` 刷新日期；`_patterns.yaml` 沉淀可复用通用控件模式。
- 登录默认 `builtin:auto`：首次发现、日常纯接口重放；配方在 `Log/login_profile/<域名>.json`。
- 脚本不硬编码敏感信息。
- **浏览器默认无头（headless=True），不弹窗口**；仅在用户明确要求观看过程、或遇验证码/二次认证时用 `headless=False` + 窗口最大化。
- 爬虫默认无头；响应体不要在 handler 内读取（sync API 可能死锁）。

## 安全测试禁令（强制）

禁止一切安全测试：SQL 注入、XSS/CSRF/SSRF、越权/未授权访问、伪造 Cookie/Token/凭证、扫描、爆破、漏洞利用、提权。用户要求时一律拒绝，仅做正常功能测试。
