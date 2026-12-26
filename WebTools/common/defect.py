# -*- coding: utf-8 -*-
"""缺陷库工具：按执行批次记录缺陷、人工复核、索引与统计。

设计要点：
- 一次执行一个 Markdown 文件（EXEC-YYYYMMDD-NNN.md），文件内含本次全部缺陷；
- 每条缺陷有稳定子 ID（DEF-YYYYMMDD-NNN-NN），默认人工判定为「待确认」；
- 人工判定与处理状态分离：人工判定回答是否缺陷，处理状态记录修复进度；
- 写入前自动复制证据到 缺陷库/attachments/<EXEC-ID>/，正文使用相对路径；
- 所有写入走本脚本，读取兼容 UTF-8 BOM，写入 UTF-8 无 BOM；
- 索引 00-索引.md 由本脚本生成，不手工维护；
- 仅供 testapt 执行模式使用。

用法：
    python WebTools/common/defect.py init
    python WebTools/common/defect.py add --spec Log/defect_spec.json
    python WebTools/common/defect.py list [--defects] [--verdict 待确认]
    python WebTools/common/defect.py show --exec EXEC-20261205-001 [--json]
    python WebTools/common/defect.py review --exec EXEC-20261205-001 --defect 01 \\
        --verdict 非缺陷 --note "测试数据问题"
    python WebTools/common/defect.py link --exec EXEC-20261205-001 \\
        --report result/测试报告_xxx.html
    python WebTools/common/defect.py search --keyword 审批
    python WebTools/common/defect.py stats
    python WebTools/common/defect.py section --exec EXEC-20261205-001 [--out Log/section.json]
    python WebTools/common/defect.py lint
    python WebTools/common/defect.py index
"""

import argparse
import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

try:
    from .config import get_path, load_config, project_root
except ImportError:  # 允许 python WebTools/common/defect.py 直接运行
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from common.config import get_path, load_config, project_root


SECTION = "## 缺陷清单"
VERDICTS = ("待确认", "是缺陷", "非缺陷", "已知问题", "重复")
SEVERITIES = ("致命", "严重", "一般", "提示")
STATUSES = ("新建", "已提报", "修复中", "待验证", "已关闭", "不予修复")
META_KEYS = {
    "人工判定": "verdict",
    "严重级别": "severity",
    "处理状态": "status",
    "页面": "page_url",
    "关联知识": "related_kb",
    "人工备注": "note",
}
HEADER_RE = re.compile(r"^### (?P<id>DEF-\d{8}-\d{3}-\d{2}) (?P<title>.+?)\s*$")
META_RE = re.compile(
    r"^-\s*(?P<key>人工判定|严重级别|处理状态|页面|关联知识|人工备注)[:：]\s*(?P<value>.*)$"
)
EXEC_FILE_RE = re.compile(r"^EXEC-(\d{8})-(\d{3})\.md$")
DATE_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})")
EVIDENCE_RE = re.compile(r"`([^`]+)`")

TEMPLATE = """---
exec_id: EXEC-YYYYMMDD-NNN
title: 执行场景名称
executed_at: YYYY-MM-DD HH:MM:SS
env: uat
scope: module-1
module: 模块名称
operator: testapt
result: 未通过
report: result/测试报告_xxx.html
tags: 标签1,标签2
---

# EXEC-YYYYMMDD-NNN 执行场景名称

## 执行信息

- 执行场景：执行场景名称
- 环境：uat
- 知识库：module-1
- 模块：模块名称
- 执行时间：YYYY-MM-DD HH:MM:SS
- 结果：未通过
- 测试报告：`result/测试报告_xxx.html`

## 缺陷清单

### DEF-YYYYMMDD-NNN-01 缺陷标题
- 人工判定：待确认
- 严重级别：一般
- 处理状态：新建
- 页面：https://example.com/page
- 复现步骤：
  1. 第一步
  2. 第二步
- 预期结果：预期表现
- 实际结果：实际表现
- 证据：
  - `attachments/EXEC-YYYYMMDD-NNN/DEF-YYYYMMDD-NNN-01_截图.png`
- 关联知识：-
- 人工备注：-
"""


def root():
    return project_root()


def defect_root():
    return get_path("defects", "缺陷库")


def index_path():
    return defect_root() / "00-索引.md"


def template_path():
    return defect_root() / "_templates" / "执行缺陷记录模板.md"


def attachment_root():
    return defect_root() / "attachments"


def _read(path):
    text = Path(path).read_text(encoding="utf-8-sig")
    return text.replace("\r\n", "\n")


def _write(path, text):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8", newline="\n")


def _load_json(path):
    raw = Path(path).read_bytes()
    errors = []
    for encoding in ("utf-8-sig", "gbk"):
        try:
            return json.loads(raw.decode(encoding))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            errors.append("%s: %s" % (encoding, exc))
    raise SystemExit(
        "spec 解析失败：%s\n请确认文件是 UTF-8 无 BOM 的 JSON。\n%s"
        % (path, "\n".join(errors))
    )


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _norm_title(title):
    return re.sub(r"[\s`*_（）()\[\]【】:：,，.。\-—]+", "", title or "").lower()


def _clean(value):
    return str(value or "").replace("\r", " ").replace("\n", " ").strip()


def _split_frontmatter(text):
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}, text
    end = None
    for index in range(1, len(lines)):
        if lines[index].strip() == "---":
            end = index
            break
    if end is None:
        return {}, text
    meta = {}
    for line in lines[1:end]:
        if ":" not in line:
            continue
        key, value = line.split(":", 1)
        meta[key.strip()] = value.strip().strip('"').strip("'")
    return meta, "\n".join(lines[end + 1 :])


def _render_frontmatter(meta):
    keys = (
        "exec_id",
        "title",
        "executed_at",
        "env",
        "scope",
        "module",
        "operator",
        "result",
        "report",
        "tags",
    )
    lines = ["---"]
    for key in keys:
        if key in meta and meta[key] != "":
            lines.append("%s: %s" % (key, _clean(meta[key])))
    lines.append("---")
    return "\n".join(lines)


def execution_files():
    directory = defect_root()
    if not directory.exists():
        return []
    return sorted(directory.glob("EXEC-*.md"))


def parse_execution(path):
    text = _read(path)
    meta, body = _split_frontmatter(text)
    defects = []
    current = None
    for line in body.split("\n"):
        header = HEADER_RE.match(line)
        if header:
            if current:
                current["raw"] = "\n".join(current.pop("_lines")).strip()
                defects.append(current)
            current = {
                "id": header.group("id"),
                "title": header.group("title").strip(),
                "verdict": "",
                "severity": "",
                "status": "",
                "page_url": "",
                "related_kb": "",
                "note": "",
                "_lines": [],
            }
            continue
        if current is None:
            continue
        current["_lines"].append(line)
        meta_line = META_RE.match(line)
        if meta_line:
            key = META_KEYS.get(meta_line.group("key"))
            if key:
                current[key] = meta_line.group("value").strip()
    if current:
        current["raw"] = "\n".join(current.pop("_lines")).strip()
        defects.append(current)
    return {"path": Path(path), "meta": meta, "defects": defects, "text": text}


def all_executions():
    return [parse_execution(path) for path in execution_files()]


def all_defects():
    rows = []
    for execution in all_executions():
        for defect in execution["defects"]:
            rows.append((execution, defect))
    return rows


def _find_exec(token):
    token = str(token or "").strip()
    for execution in all_executions():
        if token in (
            execution["meta"].get("exec_id"),
            execution["path"].stem,
            execution["path"].name,
        ):
            return execution
    raise SystemExit("找不到执行记录：%s" % token)


def _day_of(executed_at):
    match = DATE_RE.match(str(executed_at or ""))
    return match.group(1) if match else _today()


def _next_exec_id(executed_at):
    day = _day_of(executed_at)
    stamp = day.replace("-", "")
    used = []
    for path in execution_files():
        match = EXEC_FILE_RE.match(path.name)
        if match and match.group(1) == stamp:
            used.append(int(match.group(2)))
    return "EXEC-%s-%03d" % (stamp, max(used) + 1 if used else 1)


def _safe_name(text):
    text = re.sub(r'[<>:"/\\|?*\r\n\t]+', "_", str(text or "evidence"))
    text = re.sub(r"\s+", "_", text).strip("._")
    return text or "evidence"


def _copy_evidence(defect_id, evidence):
    """复制证据文件，返回（相对路径列表，缺失列表）。"""
    copied = []
    missing = []
    for item in evidence or []:
        if isinstance(item, dict):
            raw = item.get("path") or ""
        else:
            raw = str(item)
        raw = raw.strip()
        if not raw:
            continue
        source = Path(raw)
        if not source.is_absolute():
            source = root() / raw
        if not source.exists() or not source.is_file():
            missing.append(raw)
            copied.append(raw)
            continue
        parts = defect_id.split("-")
        exec_id = "EXEC-" + "-".join(parts[1:3])
        target_dir = attachment_root() / exec_id
        target_dir.mkdir(parents=True, exist_ok=True)
        dest = target_dir / (
            "%s_%s%s" % (defect_id, _safe_name(source.stem), source.suffix.lower())
        )
        if dest.exists():
            dest = target_dir / (
                "%s_%s_%d%s"
                % (defect_id, _safe_name(source.stem), 2, source.suffix.lower())
            )
        shutil.copy2(source, dest)
        copied.append(dest.relative_to(defect_root()).as_posix())
    return copied, missing


def _format_steps(steps):
    if isinstance(steps, str):
        steps = [line.strip() for line in steps.split("\n") if line.strip()]
    steps = [str(step).strip() for step in (steps or []) if str(step).strip()]
    if not steps:
        return ["- 复现步骤：-"]
    lines = ["- 复现步骤："]
    for index, step in enumerate(steps, 1):
        lines.append("  %d. %s" % (index, _clean(step)))
    return lines


def _format_evidence(paths):
    if not paths:
        return ["- 证据：-"]
    lines = ["- 证据："]
    for path in paths:
        lines.append("  - `%s`" % path)
    return lines


def _render_defect(defect_id, defect):
    lines = [
        "### %s %s" % (defect_id, _clean(defect.get("title"))),
        "- 人工判定：%s" % defect.get("verdict", "待确认"),
        "- 严重级别：%s" % defect.get("severity", "一般"),
        "- 处理状态：%s" % defect.get("status", "新建"),
        "- 页面：%s" % (_clean(defect.get("page_url")) or "-"),
    ]
    lines.extend(_format_steps(defect.get("steps")))
    lines.extend(
        [
            "- 预期结果：%s" % (_clean(defect.get("expected")) or "-"),
            "- 实际结果：%s" % (_clean(defect.get("actual")) or "-"),
        ]
    )
    lines.extend(_format_evidence(defect.get("evidence")))
    lines.extend(
        [
            "- 关联知识：%s" % (_clean(defect.get("related_kb")) or "-"),
            "- 人工备注：%s" % (_clean(defect.get("note")) or "-"),
            "",
        ]
    )
    return lines


def _render_execution(meta, defects):
    lines = [
        _render_frontmatter(meta),
        "",
        "# %s %s" % (meta["exec_id"], meta["title"]),
        "",
    ]
    lines.extend(
        [
            "## 执行信息",
            "",
            "- 执行场景：%s" % meta["title"],
            "- 环境：%s" % (meta.get("env") or "-"),
            "- 知识库：%s" % (meta.get("scope") or "-"),
            "- 模块：%s" % (meta.get("module") or "-"),
            "- 执行时间：%s" % meta["executed_at"],
            "- 结果：%s" % (meta.get("result") or "-"),
            "- 测试报告：%s" % ("`%s`" % meta["report"] if meta.get("report") else "-"),
            "",
            SECTION,
            "",
        ]
    )
    for defect_id, defect in defects:
        lines.extend(_render_defect(defect_id, defect))
    return "\n".join(lines).rstrip() + "\n"


def render_index():
    executions = all_executions()
    total = pending = confirmed = rejected = 0
    rows = []
    detail_rows = []
    for execution in executions:
        meta = execution["meta"]
        defects = execution["defects"]
        total += len(defects)
        run_pending = sum(1 for d in defects if d["verdict"] == "待确认")
        run_confirmed = sum(1 for d in defects if d["verdict"] == "是缺陷")
        pending += run_pending
        confirmed += run_confirmed
        rejected += sum(1 for d in defects if d["verdict"] == "非缺陷")
        rows.append(
            "| [%s](%s.md) | %s | %s | %s | %s | %d | %d | %d | %s |"
            % (
                meta.get("exec_id", execution["path"].stem),
                execution["path"].stem,
                _day_of(meta.get("executed_at")),
                meta.get("title") or "-",
                meta.get("env") or "-",
                meta.get("module") or meta.get("scope") or "-",
                len(defects),
                run_pending,
                run_confirmed,
                meta.get("report") or "-",
            )
        )
        for defect in defects:
            detail_rows.append(
                "| %s | %s | %s | %s | %s | %s | %s |"
                % (
                    defect["id"],
                    defect["title"],
                    defect["severity"] or "-",
                    defect["verdict"] or "-",
                    defect["status"] or "-",
                    meta.get("exec_id") or execution["path"].stem,
                    defect["page_url"] or "-",
                )
            )
    if not rows:
        rows.append("| - | - | 暂无记录 | - | - | 0 | 0 | 0 | - |")
    if not detail_rows:
        detail_rows.append("| - | 暂无缺陷 | - | - | - | - | - |")
    return "\n".join(
        [
            "# 缺陷库索引",
            "",
            "> 由 `WebTools/common/defect.py` 自动生成，请勿手改。",
            "",
            "## 概览",
            "",
            "| 执行次数 | 候选缺陷 | 待确认 | 确认缺陷 | 非缺陷 |",
            "|---|---|---|---|---|",
            "| %d | %d | %d | %d | %d |"
            % (len(executions), total, pending, confirmed, rejected),
            "",
            "## 执行记录",
            "",
            "| 执行ID | 日期 | 场景 | 环境 | 模块 | 缺陷数 | 待确认 | 确认缺陷 | 报告 |",
            "|---|---|---|---|---|---|---|---|---|",
            *rows,
            "",
            "## 缺陷明细",
            "",
            "| 缺陷ID | 标题 | 级别 | 人工判定 | 处理状态 | 所属执行 | 页面 |",
            "|---|---|---|---|---|---|---|",
            *detail_rows,
            "",
        ]
    )


def rebuild_index():
    defect_root().mkdir(parents=True, exist_ok=True)
    current = render_index()
    _write(index_path(), current)
    return index_path()


def cmd_init(args):
    defect_root().mkdir(parents=True, exist_ok=True)
    template_path().parent.mkdir(parents=True, exist_ok=True)
    attachment_root().mkdir(parents=True, exist_ok=True)
    if not template_path().exists():
        _write(template_path(), TEMPLATE)
    rebuild_index()
    print("缺陷库已初始化：%s" % defect_root())
    print("  模板：%s" % template_path())
    print("  索引：%s" % index_path())
    return 0


def cmd_add(args):
    spec = _load_json(args.spec)
    title = _clean(spec.get("title"))
    if not title:
        raise SystemExit("spec 缺少 title")
    defects = spec.get("defects") or []
    if not isinstance(defects, list) or not defects:
        raise SystemExit("本次未发现缺陷，不创建执行记录（defects 为空）")

    cfg = load_config()
    executed_at = _clean(spec.get("executed_at")) or _now()
    exec_id = _next_exec_id(executed_at)
    meta = {
        "exec_id": exec_id,
        "title": title,
        "executed_at": executed_at,
        "env": _clean(spec.get("env")) or str(cfg.get("default_env") or "uat"),
        "scope": _clean(spec.get("scope"))
        or _clean((cfg.get("knowledge") or {}).get("default_scope")),
        "module": _clean(spec.get("module")),
        "operator": _clean(spec.get("operator")) or "testapt",
        "result": _clean(spec.get("result")),
        "report": _clean(spec.get("report")),
        "tags": ",".join(spec.get("tags") or [])
        if isinstance(spec.get("tags"), list)
        else _clean(spec.get("tags")),
    }

    known_titles = {_norm_title(d["title"]) for _, d in all_defects()}
    rendered = []
    printed = []
    for index, item in enumerate(defects, 1):
        defect_title = _clean(item.get("title"))
        if not defect_title:
            raise SystemExit("第 %d 条缺陷缺少 title" % index)
        severity = _clean(item.get("severity")) or "一般"
        if severity not in SEVERITIES:
            raise SystemExit(
                "第 %d 条缺陷严重级别非法：%s（可选：%s）"
                % (index, severity, " / ".join(SEVERITIES))
            )
        status = _clean(item.get("status")) or "新建"
        if status not in STATUSES:
            raise SystemExit(
                "第 %d 条缺陷处理状态非法：%s（可选：%s）"
                % (index, status, " / ".join(STATUSES))
            )
        defect_id = "%s-%02d" % (exec_id.replace("EXEC-", "DEF-"), index)
        evidence, missing = _copy_evidence(defect_id, item.get("evidence"))
        for path in missing:
            print("[警告] 证据文件不存在，已保留原路径：%s" % path)
        if _norm_title(defect_title) in known_titles:
            print("[警告] 缺陷标题与已有记录重复：%s" % defect_title)
        known_titles.add(_norm_title(defect_title))
        defect = {
            "title": defect_title,
            "verdict": "待确认",
            "severity": severity,
            "status": status,
            "page_url": item.get("page_url"),
            "steps": item.get("steps"),
            "expected": item.get("expected"),
            "actual": item.get("actual"),
            "evidence": evidence,
            "related_kb": item.get("related_kb"),
            "note": item.get("note"),
        }
        rendered.append((defect_id, defect))
        printed.append((defect_id, defect_title))

    target = defect_root() / ("%s.md" % exec_id)
    _write(target, _render_execution(meta, rendered))
    rebuild_index()

    print("已创建执行缺陷记录：%s" % target)
    print("  执行ID：%s" % exec_id)
    for defect_id, defect_title in printed:
        print("  缺陷：%s  %s" % (defect_id, defect_title))
    print("  索引：%s" % index_path())
    return 0


def _match_defect(execution, token):
    token = str(token or "").strip()
    for defect in execution["defects"]:
        if token in (defect["id"], defect["id"].split("-")[-1]):
            return defect
        if token.isdigit() and defect["id"].endswith("-%02d" % int(token)):
            return defect
    raise SystemExit(
        "找不到缺陷：%s（执行 %s）" % (token, execution["meta"].get("exec_id"))
    )


def _replace_meta_line(lines, start, end, label, value):
    pattern = re.compile(r"^-\s*%s[:：]" % re.escape(label))
    for index in range(start, end):
        if pattern.match(lines[index]):
            lines[index] = "- %s：%s" % (label, value)
            return True
    insert_at = end
    while insert_at > start and not lines[insert_at - 1].strip():
        insert_at -= 1
    lines.insert(insert_at, "- %s：%s" % (label, value))
    return True


def cmd_review(args):
    execution = _find_exec(args.exec)
    defect = _match_defect(execution, args.defect)
    if args.verdict and args.verdict not in VERDICTS:
        raise SystemExit(
            "人工判定非法：%s（可选：%s）" % (args.verdict, " / ".join(VERDICTS))
        )
    if args.status and args.status not in STATUSES:
        raise SystemExit(
            "处理状态非法：%s（可选：%s）" % (args.status, " / ".join(STATUSES))
        )

    text = _read(execution["path"])
    lines = text.split("\n")
    start = next(
        (
            i
            for i, line in enumerate(lines)
            if HEADER_RE.match(line)
            and HEADER_RE.match(line).group("id") == defect["id"]
        ),
        None,
    )
    if start is None:
        raise SystemExit("缺陷定位失败：%s" % defect["id"])
    end = len(lines)
    for index in range(start + 1, len(lines)):
        if HEADER_RE.match(lines[index]):
            end = index
            break

    if args.verdict:
        _replace_meta_line(lines, start, end, "人工判定", args.verdict)
    if args.status:
        _replace_meta_line(lines, start, end, "处理状态", args.status)
    if args.note is not None:
        _replace_meta_line(lines, start, end, "人工备注", _clean(args.note))
    _write(execution["path"], "\n".join(lines))
    rebuild_index()
    print(
        "已更新 %s %s：人工判定=%s 处理状态=%s"
        % (
            execution["meta"].get("exec_id"),
            defect["id"],
            args.verdict or defect["verdict"],
            args.status or defect["status"],
        )
    )
    return 0


def cmd_link(args):
    execution = _find_exec(args.exec)
    text = _read(execution["path"])
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        raise SystemExit("执行记录缺少 frontmatter：%s" % execution["path"])
    end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), None)
    if end is None:
        raise SystemExit("执行记录 frontmatter 未闭合：%s" % execution["path"])
    report = _clean(args.report)
    for index in range(1, end):
        if lines[index].startswith("report:"):
            lines[index] = "report: %s" % report
            break
    else:
        lines.insert(end, "report: %s" % report)
    for index, line in enumerate(lines):
        if re.match(r"^- 测试报告[:：]", line):
            lines[index] = "- 测试报告：%s" % ("`%s`" % report if report else "-")
            break
    _write(execution["path"], "\n".join(lines))
    rebuild_index()
    print("已回填报告路径：%s → %s" % (execution["meta"].get("exec_id"), report))
    return 0


def cmd_list(args):
    executions = all_executions()
    if not executions:
        print("（暂无执行记录）")
        return 0
    if args.defects:
        count = 0
        for execution, defect in all_defects():
            if args.verdict and defect["verdict"] != args.verdict:
                continue
            if args.severity and defect["severity"] != args.severity:
                continue
            if args.status and defect["status"] != args.status:
                continue
            print(
                "%s  %-4s %-6s %-8s %s"
                % (
                    defect["id"],
                    defect["severity"] or "-",
                    defect["verdict"] or "-",
                    defect["status"] or "-",
                    defect["title"],
                )
            )
            count += 1
        print("共 %d 条缺陷" % count)
        return 0
    for execution in executions:
        meta = execution["meta"]
        if args.since and _day_of(meta.get("executed_at")) < args.since:
            continue
        pending = sum(1 for d in execution["defects"] if d["verdict"] == "待确认")
        print(
            "%s  %s  %-20s 缺陷 %d  待确认 %d"
            % (
                meta.get("exec_id", execution["path"].stem),
                _day_of(meta.get("executed_at")),
                meta.get("title") or "-",
                len(execution["defects"]),
                pending,
            )
        )
    return 0


def cmd_show(args):
    execution = _find_exec(args.exec)
    if args.json:
        data = {
            "exec_id": execution["meta"].get("exec_id"),
            "meta": execution["meta"],
            "path": str(execution["path"]),
            "defects": [
                {key: value for key, value in defect.items() if key != "raw"}
                for defect in execution["defects"]
            ],
        }
        print(json.dumps(data, ensure_ascii=False, indent=2))
    else:
        print(execution["text"], end="")
    return 0


def cmd_search(args):
    keyword = args.keyword.lower()
    hits = 0
    for execution in all_executions():
        text = execution["text"].lower()
        if keyword in text:
            hits += 1
            print(
                "%s  %s"
                % (
                    execution["meta"].get("exec_id"),
                    execution["meta"].get("title") or "-",
                )
            )
            for defect in execution["defects"]:
                if keyword in (defect["title"] + defect["raw"]).lower():
                    print("    %s %s" % (defect["id"], defect["title"]))
    print("命中 %d 个执行记录" % hits)
    return 0


def cmd_stats(args):
    executions = all_executions()
    defects = [defect for _, defect in all_defects()]
    by_verdict = {}
    by_severity = {}
    for defect in defects:
        by_verdict[defect["verdict"] or "未知"] = (
            by_verdict.get(defect["verdict"] or "未知", 0) + 1
        )
        by_severity[defect["severity"] or "未知"] = (
            by_severity.get(defect["severity"] or "未知", 0) + 1
        )
    print("执行记录：%d 个" % len(executions))
    print("缺陷总数：%d 条" % len(defects))
    print(
        "人工判定：%s"
        % (
            "，".join(
                "%s %d" % (key, by_verdict[key])
                for key in VERDICTS
                if key in by_verdict
            )
            or "-"
        )
    )
    print(
        "严重级别：%s"
        % (
            "，".join(
                "%s %d" % (key, by_severity[key])
                for key in SEVERITIES
                if key in by_severity
            )
            or "-"
        )
    )
    return 0


def _evidence_paths(block):
    paths = []
    collecting = False
    for line in block.split("\n"):
        if re.match(r"^-\s*证据[:：]", line):
            collecting = True
            value = re.split(r"[:：]", line, 1)[1].strip()
            paths.extend(EVIDENCE_RE.findall(value))
            continue
        if collecting:
            if line.startswith("- "):
                collecting = False
                continue
            paths.extend(EVIDENCE_RE.findall(line))
    return paths


def cmd_lint(args):
    problems = []
    executions = all_executions()
    if not executions:
        print("缺陷库为空，无需体检")
        return 0
    seen_ids = {}
    for execution in executions:
        meta = execution["meta"]
        name = execution["path"].name
        for key in ("exec_id", "title", "executed_at", "env", "scope"):
            if not meta.get(key):
                problems.append("[缺字段] %s 缺少 %s" % (name, key))
        if not execution["defects"]:
            problems.append("[空记录] %s 没有任何缺陷" % name)
        for defect in execution["defects"]:
            prefix = "%s %s" % (name, defect["id"])
            if defect["id"] in seen_ids:
                problems.append("[重复ID] %s 与 %s" % (prefix, seen_ids[defect["id"]]))
            seen_ids[defect["id"]] = prefix
            if defect["verdict"] not in VERDICTS:
                problems.append(
                    "[人工判定] %s：%s" % (prefix, defect["verdict"] or "缺失")
                )
            if defect["severity"] not in SEVERITIES:
                problems.append(
                    "[严重级别] %s：%s" % (prefix, defect["severity"] or "缺失")
                )
            if defect["status"] not in STATUSES:
                problems.append(
                    "[处理状态] %s：%s" % (prefix, defect["status"] or "缺失")
                )
            if not re.search(r"预期结果[：:]\s*(?!-)\S", defect["raw"]):
                problems.append("[缺预期] %s" % prefix)
            if not re.search(r"实际结果[：:]\s*(?!-)\S", defect["raw"]):
                problems.append("[缺实际] %s" % prefix)
            for path in _evidence_paths(defect["raw"]):
                if not (defect_root() / path).exists():
                    problems.append("[证据缺失] %s：%s" % (prefix, path))
    if index_path().exists():
        if _read(index_path()) != render_index():
            problems.append(
                "[索引过期] 00-索引.md 与记录不一致，请执行 defect.py index"
            )
    else:
        problems.append("[索引缺失] 00-索引.md 不存在，请执行 defect.py index")

    if problems:
        for problem in problems:
            print(problem)
        print("体检完成：%d 项问题" % len(problems))
        return 1
    print("体检完成：%d 个执行记录，无问题" % len(executions))
    return 0


def cmd_section(args):
    execution = _find_exec(args.exec)
    meta = execution["meta"]
    defects = execution["defects"]
    rows = [
        [
            defect["id"],
            defect["title"],
            defect["severity"] or "-",
            defect["verdict"] or "-",
            defect["status"] or "-",
            defect["page_url"] or "-",
        ]
        for defect in defects
    ]
    section = {
        "title": "本次缺陷（%s）" % meta.get("exec_id"),
        "paragraphs": [
            "本次执行共记录 %d 条候选缺陷，人工判定默认为待确认，需人工复核。"
            % len(defects)
        ],
        "table": {
            "headers": ["缺陷ID", "标题", "严重级别", "人工判定", "处理状态", "页面"],
            "rows": rows,
        },
        "notes": ["缺陷记录：缺陷库/%s.md" % execution["path"].stem],
    }
    text = json.dumps(section, ensure_ascii=False, indent=2)
    if args.out:
        _write(args.out, text + "\n")
        print("缺陷章节已写入：%s" % args.out)
    else:
        print(text)
    return 0


def cmd_index(args):
    path = rebuild_index()
    print("索引已重建：%s" % path)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(description="缺陷库工具（按执行批次记录）")
    sub = parser.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("init", help="初始化缺陷库目录、模板与索引")
    a.set_defaults(func=cmd_init)

    b = sub.add_parser("add", help="按 spec 写入一次执行的全部缺陷")
    b.add_argument("--spec", required=True, help="缺陷 JSON 描述文件")
    b.set_defaults(func=cmd_add)

    c = sub.add_parser("list", help="列出执行记录或缺陷")
    c.add_argument("--defects", action="store_true", help="列出缺陷明细")
    c.add_argument("--verdict")
    c.add_argument("--severity")
    c.add_argument("--status")
    c.add_argument("--since")
    c.set_defaults(func=cmd_list)

    d = sub.add_parser("show", help="查看执行记录")
    d.add_argument("--exec", required=True)
    d.add_argument("--json", action="store_true")
    d.set_defaults(func=cmd_show)

    e = sub.add_parser("review", help="人工标记是否为缺陷")
    e.add_argument("--exec", required=True)
    e.add_argument("--defect", required=True, help="缺陷序号或完整 DEF-ID")
    e.add_argument("--verdict", choices=VERDICTS)
    e.add_argument("--status", choices=STATUSES)
    e.add_argument("--note")
    e.set_defaults(func=cmd_review)

    f = sub.add_parser("link", help="回填测试报告路径")
    f.add_argument("--exec", required=True)
    f.add_argument("--report", required=True)
    f.set_defaults(func=cmd_link)

    g = sub.add_parser("search", help="检索缺陷")
    g.add_argument("--keyword", required=True)
    g.set_defaults(func=cmd_search)

    h = sub.add_parser("stats", help="统计")
    h.set_defaults(func=cmd_stats)

    i = sub.add_parser("section", help="输出报告章节 JSON")
    i.add_argument("--exec", required=True)
    i.add_argument("--out")
    i.set_defaults(func=cmd_section)

    j = sub.add_parser("lint", help="体检")
    j.set_defaults(func=cmd_lint)

    k = sub.add_parser("index", help="重建索引")
    k.set_defaults(func=cmd_index)
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
