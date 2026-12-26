# 场景脚本库（场景脚本 + 场景用例清单）

与 `系统知识库/`、`缺陷库/` 同级。**所有可复用的测试执行脚本与对应场景用例清单都放这里**，执行前先检索、命中即复用，不再临时重写。

## 目录约定

```
场景脚本库/
├─ 00-模块索引.md          # 模块路由（模块 = 知识库 scope，1:1）
├─ _模板/场景用例.md       # 新模块清单模板
├─ <模块>/                 # 如 模块1；新建知识库模块时由 kb.py init 自动创建
│  ├─ 场景用例.md          # 本模块唯一回归清单
│  ├─ 01-通用/             # 场景分类目录（两位数字前缀，用户指定分类时建立）
│  ├─ ...
│  └─ 99-未归档场景/       # 用户未指定分类时统一落这里
```

- 模块名 = `WebTools/common/test-digital-human.config.yaml` 中 `knowledge.scopes[].dir`。
- 脚本命名：沿用业务名，不在文件名里塞环境前缀以外的信息；环境差异用 `SIT`/`UAT` 前缀区分。
- 新建模块：`python WebTools/common/kb.py init --name "模块名" --type module`（自动建用例目录与清单）；补建用 `caselib.py new-module`。

## 场景用例清单

每个模块一份 `场景用例.md`，固定四段结构：

```
# <模块> 场景用例              头部说明
## 场景总览                    统计表 + 分类导航（脚本生成，勿手改）
<!-- case-lib:overview:start --> … <!-- case-lib:overview:end -->
## 场景用例                    按分类分节，每节一张表
### <分类>（N）                <a id="cat-<分类>"></a>
## 用例详情                    长步骤说明 ### <用例ID>
```

「场景总览」由 `caselib.py sync-manifest` 依据下方分类表自动重算（总数/状态分布/分类数 + 分类导航表），**不要手工修改标记块内容**；改动任何用例行（新增/删行/改状态）后必须跑 `sync-manifest` 再 `validate`。主表列固定：

| 列 | 说明 |
|---|---|
| 用例ID | `CASE-<模块前缀>-<分类缩写>-<序号>`，全库唯一 |
| 场景分类 | 对应二级目录名 |
| 场景名 | 一句话业务描述 |
| 触发关键词 | 用户可能说法，`/` 分隔，供 `caselib match` 匹配 |
| 脚本路径 | 相对项目根，如 `场景脚本库/<模块>/01-通用/xxx.py` |
| 检查点 | 可空；多条用 `；`，如 `CP1 提交后状态=审批中；CP2 生成编号` |
| 默认环境 | 如 `uat` |
| 前置/参数 | 前置数据与常用参数 |
| 状态 | `可用` / `待验证` / `已废弃` / `重复` |
| 最近验证 | `YYYY-MM-DD` 或 `YYYY-MM-DD PASS` |

长步骤、前置数据、期望细节写在表下 `### <用例ID>` 小节。

## 场景分类与未归档规则

| 情形 | 落库方式 |
|---|---|
| 用户明确指定分类 | 用用户的分类名：目录 `场景脚本库/<模块>/NN-<分类>/`，清单新开 `### <分类>（N）` |
| 用户未指定分类 | 场景名由 testapt 自行命名，分类固定 `未归档场景`，目录 `场景脚本库/<模块>/99-未归档场景/`，ID 缩写 `UNC` |

- 分类目录用 `caselib.py new-category` 创建；登记用 `add-case`（自动分配 ID、建目录、插行、刷新总览）。
- 新分类的 ID 缩写：优先 `--abbr`，其次从既有行反推；同模块内同一分类必须一致（`validate` 检查）。
- 已有分类不因新规则迁移，只有新增用例受此规则约束。

## 修改场景名/检查点

```bash
python WebTools/common/caselib.py update <CASE-ID> \
    [--name 场景名] [--keywords 触发词] [--checkpoints "CP1 …；CP2 …"] \
    [--status 可用|待验证|已废弃|重复] [--env uat] \
    [--precondition 前置] [--category 分类] [--script 脚本路径] [--dry-run]
```

- 只改**清单里的期望描述**；脚本实际判定仍以 `checkpoint()` 输出为准，需同步必须改脚本。
- 改 `--category` 时自动建/校验目标目录，并整行迁移到对应分节，随后刷新总览。
- 手改表格行也可（改完必须 `sync-manifest` + `validate`），但总览标记块内禁止手改。

## 脚本执行契约

公共实现：`WebTools/common/case_result.py`。用例脚本统一在判定点调用 `checkpoint()`，退出时必输出 `RESULT`，未捕获异常按类型映射 `FAIL`/`BLOCKED`。

1. CLI 支持 `--env <环境>`、`--domain <域名>`、`--dry-run`（走流程不提交）；写操作开关沿用脚本既有约定（如 `--submit`）。
2. 结尾输出（供 `caselib run` 解析）：
   ```
   RESULT: PASS|FAIL|BLOCKED
   CHECKPOINT: <检查点名> | PASS|FAIL|SKIP | <证据/实际值>
   ```
3. 退出码：`0=PASS`、`1=FAIL`、`2=BLOCKED`。
4. 加检查点的方式（脚本内）：
   ```python
   from common.case_result import checkpoint, skip, mark_failed, run
   checkpoint("登录", True, "uat 账号")          # PASS
   checkpoint("流程信息页", has_submit, page.url) # 按布尔判定
   skip("提交", "DRY 未提交")
   mark_failed("节点未推进")                      # 不中断，收尾统一 FAIL
   run(main, title="...")                        # 包装 main()，自动分类异常
   ```
   模块级脚本（无法包 main）用 `from common.case_result import install; install()`。
   检查点命名建议：`登录`、`填表`、`流程信息页`、`提交`、`审批推进`、`归档`、`数据回读`。
5. 日志/截图统一落 `Log/`；账号一律 `accounts.get_account(env, role)`；公共能力 import `common`。
6. 项目路径通过"向上查找 `WebTools` 目录"定位，不写死绝对路径。

## 执行与沉淀流程

1. **先检索**：`python WebTools/common/caselib.py match --query "<用户意图>"`。
2. **命中即用**：单条 `run <CASE-ID>`；批量回归 `run-suite [--module X] [--status 待验证] [--ids ...]`。命中后需要改动就在该脚本内改，不另起炉灶。
3. **未命中才新建**：写薄脚本到目标目录（用户给了分类就按用户的，没给就 `99-未归档场景`），补齐执行契约，再用 `add-case` 登记（自动 ID/插行/刷新总览）。
4. **收尾校验**：`python WebTools/common/caselib.py sync-manifest --all` 刷新总览；再 `python WebTools/common/caselib.py validate` 必须通过；失败先修清单/路径。

## caselib 常用命令

```bash
python WebTools/common/caselib.py list [--module 模块1] [--status 可用]
python WebTools/common/caselib.py match --query "<意图>"
python WebTools/common/caselib.py show <CASE-ID>
python WebTools/common/caselib.py run <CASE-ID> --env uat --dry-run
python WebTools/common/caselib.py run-suite --module 模块1 --status 待验证 --dry-run
python WebTools/common/caselib.py new-module --name "<模块名>" --scope <scope-id> --dry-run
python WebTools/common/caselib.py new-category --module 模块1 --name "<分类名>"
python WebTools/common/caselib.py add-case --module 模块1 --name "..." --script 场景脚本库/模块1/99-未归档场景/x.py
python WebTools/common/caselib.py update <CASE-ID> --name "..." --checkpoints "..."
python WebTools/common/caselib.py sync-manifest --all [--check]
python WebTools/common/caselib.py validate [--strict-dir]
python WebTools/common/caselib.py stats
```
