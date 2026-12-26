# 参与共建 testapt（CONTRIBUTING）

感谢你参与共建！testapt 的目标是成长为一个**知识驱动的自主功能测试数字人**。本文件说明贡献流程与约定。

## 行为准则

- 尊重每一位参与者，讨论对事不对人；
- 只做**正常功能测试**方向的贡献，拒绝任何安全测试（SQL 注入、XSS、越权等）相关代码与讨论；
- 缺陷判定遵循"人工复核"原则：agent 只记录候选缺陷，`人工判定` 字段由人工维护。

## 贡献方式

### 1. 报告问题（Issue）

提交 Issue 时请包含：

- 复现步骤 / 使用的指令原文；
- 期望行为 vs 实际行为；
- 相关日志（`Log/` 下脱敏后）与报告路径（`result/`）；
- **注意：不要粘贴账号密码、Cookie、登录配方等敏感信息**。

### 2. 提交代码（Pull Request）

#### 分支与提交

- 从 `main` 拉取特性分支，命名 `feat/xxx`、`fix/xxx`、`docs/xxx`；
- 提交信息用一句话说清"改了什么、为什么"；
- 一个 PR 只做一件事，避免大而全。

#### 代码约定

- **公共库优先**：新能力先看 `WebTools/common/` 是否已有，有则 import，没有则沉淀到公共库后再 import；禁止整段复制旧脚本改参数；
- **薄脚本原则**：场景脚本只写差异（页面、字段、按钮文案），通用操作全部调公共库；
- **路径**：一律相对项目根，禁止写死绝对路径（`project_root()` 已统一处理）；
- **账号**：一律经 `accounts.get_account(env, role)` 读取，禁止写死任何凭据；
- **执行契约**：用例脚本统一用 `common.case_result`（`checkpoint()` 判定 + `RESULT: PASS|FAIL|BLOCKED` 收尾）；
- **数据落盘**：YAML 是唯一事实来源，`testassets/*/views/`、`08-页面控件地图.md` 等自动生成视图禁止手改；
- 编码统一 UTF-8；Python 用 `python -X utf8` 运行兼容 Windows。

#### 提交前自检

```bash
python WebTools/common/selfcheck.py --strict        # 知识沉淀自检
python WebTools/common/caselib.py validate          # 场景清单校验
python WebTools/common/graphlib.py validate --strict --all   # 图谱校验（改了图谱时）
python WebTools/common/uimap.py validate --strict --all      # 控件地图校验（改了 ui-map 时）
```

全部通过再提交 PR。

### 3. 贡献知识（非代码）

testapt 的能力上限取决于知识质量，以下贡献同样欢迎：

- **踩坑记录**：选择器兜底、弹窗、进程、代理等实操坑（写入 `05-踩坑记录.md`）；
- **登录配方模式**：新 SSO/CAS 场景的 `login_provider` 参考实现（`WebTools/common/testapt-engine/references/`）；
- **报告模板**：`report.py` 的新章节类型与排版改进。

## 路线图贡献方向

当前处于 **Level 2（增强辅助/助理级）**，向 Level 3 演进的重点：

| 方向 | 说明 |
|---|---|
| 测试计划规划 | 从模糊业务目标自主拆解多步测试计划，执行中动态调整 |
| 影响分析 | 基于 `testassets/` 图谱做改动影响范围推理 |
| 用例推荐 | 基于知识库的系统理解推荐用例设计 |
| 知识可信度 | 更精细的 `verified/partial/hypothesis` 状态流转与过期管理 |

## 许可

提交 PR 即表示你同意以 **AGPL-3.0** 授权你的贡献，项目版权归 **romanticAK** 持有并主导。
