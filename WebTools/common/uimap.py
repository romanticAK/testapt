# -*- coding: utf-8 -*-
"""页面控件地图（UI Map）：页面控件定位、动作、等待、弹窗与跳转的唯一读写入口。

定位与边界：
- 本工具只管“怎么找到并操作控件”，业务取值/编码/校验仍在知识库 02/03/04/05；
- 每个知识库一份地图：系统知识库/<库>/ui-map/<page_id>.yaml；
- 通用控件模式：ui-map/_patterns.yaml；人读总览：ui-map/08-页面控件地图.md（自动生成）；
- 页面跳转 transitions 目前只记录、不驱动执行。

页面结构（YAML）：
    page_id: contract.create              # <库>.<功能>[.<页签/弹窗>]，全局唯一
    module: contract
    title: 合同起草-申请页（新建合同）
    route: "/index.html#/contract/create"
    env: [uat, sit]
    status: active                        # active / draft / deprecated
    verified: 2026-12-19
    kb_refs: [KB-20261208-010]            # 关联 02/03/05/07 条目 ID
    state_detect: ["url~=#/contract/create"]
    controls:
      - key: otherName                    # 控件逻辑名，优先用接口字段名
        label: 他方经办人姓名
        kind: input                       # input/select/cascader/radio/checkbox/upload/date/picker/button/table/link/text
        when: "合同形式=电子"              # 出现条件（可空）
        locators:                         # 按优先级排列，全部实测
          - {sel: "input[placeholder*='姓名']", verified: 2026-12-19}
        action: fill                      # fill/click/choose/select/upload/read/check/press/hover
        value_ref: "03#字段取值说明"        # 取值来源，不在此存取值全集
        post_wait: "300ms"
        step: steps.legal.fill_agent_info # 已有实现函数（可空）
        status: verified                  # verified / draft / deprecated
        verified: 2026-12-19
        pitfalls: [{text: "选电子后法务tab才渲染", kb_ref: KB-20261127-003}]
    dialogs:
      - key: submit_warning
        trigger: "点提交后"
        detect: ".el-dialog:visible"
        actions:
          continue: {locator: "button:has-text('继续提交')", force: true}
    transitions:
      - {event: submit_success, to: contract.list, evidence: "跳转 #/contract/home"}

常用命令：
    python WebTools/common/uimap.py list [--scope contract]
    python WebTools/common/uimap.py get contract.create [--json]
    python WebTools/common/uimap.py find --query "他方经办人"
    python WebTools/common/uimap.py add-page contract.create --title "..." --module contract --route "..."
    python WebTools/common/uimap.py add-control contract.create --key otherName --label "..." \
        --kind input --action fill --locator "input[placeholder*='姓名']" --step steps.legal.fill_agent_info
    python WebTools/common/uimap.py promote contract.create --key otherName [--locator "..."]
    python WebTools/common/uimap.py validate [--days 30] [--strict] [--scope contract | --all]
    python WebTools/common/uimap.py export [--scope contract | --all]
"""

import argparse
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

try:
    import yaml
    from . import kb
    from .config import project_root
except ImportError:  # 允许 python WebTools/common/uimap.py 直接运行
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import yaml
    from common import kb
    from common.config import project_root

UI_MAP_DIR = "ui-map"
PATTERNS_FILE = "_patterns.yaml"
INDEX_FILE = "_index.yaml"
DOC_FILE = "08-页面控件地图.md"

KINDS = (
    "input",
    "select",
    "cascader",
    "radio",
    "checkbox",
    "upload",
    "date",
    "picker",
    "button",
    "table",
    "link",
    "text",
)
ACTIONS = (
    "fill",
    "click",
    "choose",
    "select",
    "upload",
    "read",
    "check",
    "press",
    "hover",
)
CONTROL_STATUSES = ("verified", "draft", "deprecated")
PAGE_STATUSES = ("active", "draft", "deprecated")

PAGE_ID_RE = re.compile(r"^[a-z][a-z0-9]*(\.[a-z0-9][a-z0-9_-]*)+$")
CONTROL_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_.-]*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
KB_ID_RE = re.compile(r"KB-\d{8}-\d{3}")


def ui_map_dir(rec=None):
    return kb.scope_dir(rec) / UI_MAP_DIR


def _read_yaml(path, default=None):
    if not path.exists():
        return default
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    except Exception as exc:
        raise SystemExit("YAML 解析失败 %s：%s" % (path, exc))
    return default if data is None else data


def _write_yaml(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = yaml.safe_dump(
        data, allow_unicode=True, sort_keys=False, default_flow_style=False, width=1000
    )
    path.write_text(text, encoding="utf-8", newline="\n")


def load_patterns(rec=None):
    data = _read_yaml(ui_map_dir(rec) / PATTERNS_FILE, {}) or {}
    return data.get("patterns") or {}


def page_files(rec=None):
    directory = ui_map_dir(rec)
    if not directory.exists():
        return []
    return sorted(
        p
        for p in directory.glob("*.yaml")
        if p.is_file() and not p.name.startswith("_")
    )


def load_pages(rec=None):
    pages = []
    for path in page_files(rec):
        data = _read_yaml(path, {}) or {}
        if isinstance(data, dict):
            data["_file"] = path.name
        pages.append(data)
    return pages


def find_page_file(page_id, rec=None):
    for path in page_files(rec):
        if path.stem == page_id:
            return path
    return None


def load_page(page_id, rec=None):
    path = find_page_file(page_id, rec)
    if not path:
        raise SystemExit("找不到页面：%s（清单：uimap.py list）" % page_id)
    return _read_yaml(path, {}) or {}


def save_page(page, rec=None):
    page = {k: v for k, v in page.items() if k != "_file"}
    page_id = page.get("page_id")
    if not page_id:
        raise SystemExit("页面缺少 page_id")
    _write_yaml(ui_map_dir(rec) / ("%s.yaml" % page_id), page)


def _today():
    return date.today().strftime("%Y-%m-%d")


def _parse_date(text):
    if not isinstance(text, str) or not DATE_RE.match(text):
        return None
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def _stale(text, days):
    parsed = _parse_date(text)
    if not parsed:
        return False
    return (date.today() - parsed).days > days


def _scope_list(args):
    if getattr(args, "all", False):
        return kb.load_registry()
    kb.set_scope(getattr(args, "scope", None))
    return [kb.current_scope()]


def _kb_ids(rec):
    try:
        return {e["id"] for e in kb.all_entries(rec)}
    except Exception:
        return set()


def _kb_ref_errors(refs, ids, where):
    errors = []
    if refs is None:
        return errors
    if not isinstance(refs, list):
        return ["%s: kb_refs 必须是列表" % where]
    for item in refs:
        text = str(item)
        for token in KB_ID_RE.findall(text):
            if ids and token not in ids:
                errors.append("%s: 引用条目不存在 %s" % (where, token))
    return errors


def validate_page(page, ids, patterns, days, stem=None):
    errors, warnings = [], []
    page_id = page.get("page_id")
    tag = page_id or (stem or "<未知页面>")
    if not isinstance(page_id, str) or not PAGE_ID_RE.match(page_id):
        errors.append("%s: page_id 非法（需形如 contract.create[.页签]）" % tag)
    if stem is not None and page_id and stem != page_id:
        errors.append("%s: 文件名 %s.yaml 与 page_id 不一致" % (tag, stem))
    if not page.get("module"):
        errors.append("%s: 缺少 module" % tag)
    if not page.get("title"):
        errors.append("%s: 缺少 title" % tag)
    if not page.get("route"):
        errors.append("%s: 缺少 route" % tag)
    status = page.get("status", "active")
    if status not in PAGE_STATUSES:
        errors.append("%s: status 非法 %r" % (tag, status))
    verified = page.get("verified")
    if not _parse_date(verified):
        errors.append("%s: verified 缺失或非 YYYY-MM-DD" % tag)
    elif status != "draft" and _stale(verified, days):
        warnings.append("%s: 页面超 %d 天未验证（%s）" % (tag, days, verified))
    errors.extend(_kb_ref_errors(page.get("kb_refs"), ids, tag))
    state_detect = page.get("state_detect")
    if state_detect is not None and (
        not isinstance(state_detect, list)
        or any(not isinstance(x, str) or not x.strip() for x in state_detect)
    ):
        errors.append("%s: state_detect 必须是非空字符串列表" % tag)

    controls = page.get("controls")
    if controls is None:
        controls = []
    if not isinstance(controls, list):
        errors.append("%s: controls 必须是列表" % tag)
        controls = []
    elif not controls:
        warnings.append("%s: 暂无控件" % tag)
    seen_keys = set()
    for idx, c in enumerate(controls):
        ctag = "%s.controls[%d]" % (tag, idx)
        if not isinstance(c, dict):
            errors.append("%s: 控件必须是映射" % ctag)
            continue
        key = c.get("key")
        if not isinstance(key, str) or not CONTROL_KEY_RE.match(key):
            errors.append("%s: key 非法 %r" % (ctag, key))
        elif key in seen_keys:
            errors.append("%s: key 重复 %s" % (ctag, key))
        else:
            seen_keys.add(key)
            ctag = "%s.%s" % (tag, key)
        if not c.get("label"):
            errors.append("%s: 缺少 label" % ctag)
        if c.get("kind") not in KINDS:
            errors.append(
                "%s: kind 非法 %r（可选 %s）" % (ctag, c.get("kind"), "/".join(KINDS))
            )
        if c.get("action") not in ACTIONS:
            errors.append("%s: action 非法 %r" % (ctag, c.get("action")))
        use = c.get("use")
        if use:
            pat = patterns.get(use)
            if not isinstance(pat, dict):
                errors.append("%s: use 指向的模式不存在 %s" % (ctag, use))
        locators = c.get("locators")
        if not isinstance(locators, list) or not locators:
            errors.append("%s: locators 必须是非空列表" % ctag)
        else:
            for li, loc in enumerate(locators):
                if not isinstance(loc, dict) or not str(loc.get("sel") or "").strip():
                    errors.append("%s: locators[%d] 缺少 sel" % (ctag, li))
                    continue
                if loc.get("verified") and not _parse_date(loc["verified"]):
                    errors.append(
                        "%s: locators[%d].verified 非 YYYY-MM-DD" % (ctag, li)
                    )
                elif loc.get("verified") and _stale(loc["verified"], days):
                    warnings.append(
                        "%s: 定位器 %d 超 %d 天未验证（%s）"
                        % (ctag, li + 1, days, loc["verified"])
                    )
        cstatus = c.get("status", "verified")
        if cstatus not in CONTROL_STATUSES:
            errors.append("%s: status 非法 %r" % (ctag, cstatus))
        cverified = c.get("verified") or verified
        if c.get("verified") and not _parse_date(c["verified"]):
            errors.append("%s: verified 非 YYYY-MM-DD" % ctag)
        elif cstatus == "verified" and cverified and _stale(cverified, days):
            warnings.append("%s: 控件超 %d 天未验证（%s）" % (ctag, days, cverified))
        if cstatus == "draft":
            warnings.append("%s: 草稿控件待验证" % ctag)
        errors.extend(_kb_ref_errors(c.get("kb_refs"), ids, ctag))
        value_ref = c.get("value_ref")
        if value_ref:
            for token in KB_ID_RE.findall(str(value_ref)):
                if ids and token not in ids:
                    errors.append("%s: value_ref 引用条目不存在 %s" % (ctag, token))
        for pi, pit in enumerate(c.get("pitfalls") or []):
            if not isinstance(pit, dict) or not pit.get("text"):
                errors.append("%s: pitfalls[%d] 缺少 text" % (ctag, pi))
            elif pit.get("kb_ref") and ids:
                for token in KB_ID_RE.findall(str(pit["kb_ref"])):
                    if token not in ids:
                        errors.append(
                            "%s: pitfalls[%d] 引用条目不存在 %s" % (ctag, pi, token)
                        )

    dialogs = page.get("dialogs") or []
    if not isinstance(dialogs, list):
        errors.append("%s: dialogs 必须是列表" % tag)
        dialogs = []
    dialog_keys = set()
    for idx, d in enumerate(dialogs):
        dtag = "%s.dialogs[%d]" % (tag, idx)
        if not isinstance(d, dict):
            errors.append("%s: 弹窗必须是映射" % dtag)
            continue
        if not d.get("key"):
            errors.append("%s: 缺少 key" % dtag)
        elif d["key"] in dialog_keys:
            errors.append("%s: key 重复 %s" % (dtag, d["key"]))
        else:
            dialog_keys.add(d["key"])
        if not d.get("detect"):
            errors.append("%s: 缺少 detect" % dtag)
        actions = d.get("actions")
        if not isinstance(actions, dict) or not actions:
            errors.append("%s: actions 必须是非空映射" % dtag)
        else:
            for name, act in actions.items():
                if (
                    not isinstance(act, dict)
                    or not str(act.get("locator") or "").strip()
                ):
                    errors.append("%s.actions.%s: 缺少 locator" % (dtag, name))

    transitions = page.get("transitions") or []
    if not isinstance(transitions, list):
        errors.append("%s: transitions 必须是列表" % tag)
        transitions = []
    for idx, t in enumerate(transitions):
        ttag = "%s.transitions[%d]" % (tag, idx)
        if not isinstance(t, dict) or not t.get("event") or not t.get("to"):
            errors.append("%s: 需要 on 与 to" % ttag)
    return errors, warnings


def validate_scope(rec, days=30):
    errors, warnings = [], []
    ids = _kb_ids(rec)
    patterns = load_patterns(rec)
    directory = ui_map_dir(rec)
    seen_page_ids = {}
    pages = []
    if not directory.exists():
        warnings.append("ui-map 目录不存在：%s" % directory)
        return (
            errors,
            warnings,
            {"pages": 0, "controls": 0, "verified": 0, "draft": 0, "stale": 0},
        )
    for path in page_files(rec):
        try:
            page = _read_yaml(path, {}) or {}
        except SystemExit as exc:
            errors.append(str(exc))
            continue
        if not isinstance(page, dict):
            errors.append("%s: YAML 顶层必须是映射" % path.name)
            continue
        e, w = validate_page(page, ids, patterns, days, stem=path.stem)
        errors.extend(e)
        warnings.extend(w)
        pid = page.get("page_id")
        if pid:
            if pid in seen_page_ids:
                errors.append(
                    "page_id 重复：%s（%s 与 %s）"
                    % (pid, seen_page_ids[pid], path.name)
                )
            seen_page_ids[pid] = path.name
        pages.append(page)

    page_ids = {p.get("page_id") for p in pages}
    for page in pages:
        for t in page.get("transitions") or []:
            if isinstance(t, dict) and t.get("to") and t["to"] not in page_ids:
                warnings.append(
                    "%s: transitions.to 指向未登记页面 %s（仅记录）"
                    % (page.get("page_id"), t["to"])
                )

    stats = {"pages": len(pages), "controls": 0, "verified": 0, "draft": 0, "stale": 0}
    for page in pages:
        for c in page.get("controls") or []:
            if not isinstance(c, dict):
                continue
            stats["controls"] += 1
            cstatus = c.get("status", "verified")
            if cstatus == "draft":
                stats["draft"] += 1
            elif cstatus == "verified":
                stats["verified"] += 1
                cv = c.get("verified") or page.get("verified")
                if _stale(cv, days):
                    stats["stale"] += 1
    return errors, warnings, stats


def _md_cell(value):
    return (
        str(value if value is not None else "").replace("|", "\\|").replace("\n", " ")
    )


def _primary_locator(control):
    locs = control.get("locators") or []
    if not locs:
        return ""
    first = locs[0]
    return first.get("sel", "") if isinstance(first, dict) else str(first)


def export_scope(rec):
    directory = ui_map_dir(rec)
    pages = sorted(load_pages(rec), key=lambda p: str(p.get("page_id") or ""))
    patterns = load_patterns(rec)
    index_rows = []
    lines = [
        "# 08 页面控件地图（%s）" % rec.get("name", rec.get("id")),
        "",
        "> 由 `python WebTools/common/uimap.py export` 自动生成，勿手改；"
        "修改请用 `uimap.py add-control / promote` 或编辑 `ui-map/<page_id>.yaml`。",
        "> 职责边界：本图只存“怎么找到并操作控件”；业务取值/规则查 02/03/04/05。",
        "",
    ]
    control_total = 0
    draft_total = 0
    for page in pages:
        controls = [c for c in (page.get("controls") or []) if isinstance(c, dict)]
        control_total += len(controls)
        draft_total += len(
            [c for c in controls if c.get("status", "verified") == "draft"]
        )
        index_rows.append(
            {
                "page_id": page.get("page_id"),
                "title": page.get("title"),
                "module": page.get("module"),
                "route": page.get("route"),
                "status": page.get("status", "active"),
                "verified": page.get("verified"),
                "controls": len(controls),
                "draft": len(
                    [c for c in controls if c.get("status", "verified") == "draft"]
                ),
                "file": page.get("_file"),
            }
        )
    lines.append(
        "共 %d 个页面 / %d 个控件（草稿 %d），通用模式 %d 个。"
        % (len(pages), control_total, draft_total, len(patterns))
    )
    lines.append("")
    lines.append("| 页面ID | 标题 | 模块 | 路由 | 状态 | 验证日期 | 控件数 | 草稿 |")
    lines.append("|---|---|---|---|---|---|---|---|")
    for row in index_rows:
        lines.append(
            "| %s | %s | %s | %s | %s | %s | %s | %s |"
            % tuple(
                _md_cell(row.get(k))
                for k in (
                    "page_id",
                    "title",
                    "module",
                    "route",
                    "status",
                    "verified",
                    "controls",
                    "draft",
                )
            )
        )
    lines.append("")
    for page in pages:
        lines.append("## %s（%s）" % (page.get("title", ""), page.get("page_id", "")))
        lines.append("")
        lines.append("- 路由：`%s`" % (page.get("route", "")))
        lines.append(
            "- 环境：%s ｜ 状态：%s ｜ 验证日期：%s"
            % (
                ", ".join(page.get("env") or []) or "-",
                page.get("status", "active"),
                page.get("verified", "-"),
            )
        )
        if page.get("state_detect"):
            lines.append(
                "- 页面识别：%s" % "；".join("`%s`" % x for x in page["state_detect"])
            )
        if page.get("kb_refs"):
            lines.append("- KB 引用：%s" % ", ".join(str(x) for x in page["kb_refs"]))
        lines.append("")
        lines.append("### 控件")
        lines.append("")
        lines.append(
            "| key | 标签 | 类型 | 动作 | 出现条件 | 首选定位器 | 兜底/备注 | 实现(step) | 状态 | 验证 |"
        )
        lines.append("|---|---|---|---|---|---|---|---|---|---|")
        for c in page.get("controls") or []:
            if not isinstance(c, dict):
                continue
            locs = c.get("locators") or []
            first = _primary_locator(c)
            rest = []
            for loc in locs[1:]:
                if isinstance(loc, dict):
                    rest.append(loc.get("sel", ""))
            for pit in c.get("pitfalls") or []:
                if isinstance(pit, dict) and pit.get("text"):
                    rest.append("坑：" + str(pit["text"]))
            lines.append(
                "| %s | %s | %s | %s | %s | `%s` | %s | %s | %s | %s |"
                % (
                    _md_cell(c.get("key")),
                    _md_cell(c.get("label")),
                    _md_cell(c.get("kind")),
                    _md_cell(c.get("action")),
                    _md_cell(c.get("when", "")),
                    _md_cell(first).replace("`", "'"),
                    _md_cell("；".join(rest)),
                    _md_cell(c.get("step", "")),
                    _md_cell(c.get("status", "verified")),
                    _md_cell(c.get("verified") or page.get("verified", "")),
                )
            )
        lines.append("")
        dialogs = page.get("dialogs") or []
        if dialogs:
            lines.append("### 弹窗")
            lines.append("")
            lines.append("| key | 触发 | 识别 | 动作 |")
            lines.append("|---|---|---|---|")
            for d in dialogs:
                if not isinstance(d, dict):
                    continue
                acts = d.get("actions") or {}
                act_text = "；".join(
                    "%s=%s%s"
                    % (
                        n,
                        (a or {}).get("locator", ""),
                        " (force)" if (a or {}).get("force") else "",
                    )
                    for n, a in acts.items()
                )
                lines.append(
                    "| %s | %s | `%s` | %s |"
                    % (
                        _md_cell(d.get("key")),
                        _md_cell(d.get("trigger", "")),
                        _md_cell(d.get("detect", "")).replace("`", "'"),
                        _md_cell(act_text),
                    )
                )
            lines.append("")
        transitions = page.get("transitions") or []
        if transitions:
            lines.append("### 跳转（仅记录）")
            lines.append("")
            lines.append("| 触发 | 目标页面 | 证据 |")
            lines.append("|---|---|---|")
            for t in transitions:
                if not isinstance(t, dict):
                    continue
                lines.append(
                    "| %s | %s | %s |"
                    % (
                        _md_cell(t.get("event")),
                        _md_cell(t.get("to")),
                        _md_cell(t.get("evidence", "")),
                    )
                )
            lines.append("")
    directory.mkdir(parents=True, exist_ok=True)
    (directory / DOC_FILE).write_text(
        "\n".join(lines).strip() + "\n", encoding="utf-8", newline="\n"
    )
    _write_yaml(
        directory / INDEX_FILE,
        {"scope": rec.get("id"), "generated": _today(), "pages": index_rows},
    )
    return directory / DOC_FILE, index_rows


def ensure_scope(rec=None):
    """确保知识库有 ui-map 骨架（_patterns.yaml / _index.yaml / 08-页面控件地图.md）。

    已有页面文件不会被改动；供 kb.py init 与 caselib.py new-module 自动调用，
    保证现有模块与后续新增模块都具备页面控件地图。
    """
    rec = rec or kb.current_scope()
    directory = ui_map_dir(rec)
    directory.mkdir(parents=True, exist_ok=True)
    patterns_path = directory / PATTERNS_FILE
    if not patterns_path.exists():
        patterns_path.write_text(
            "# 页面控件地图 - 通用控件模式（跨页面复用，避免每页重复抄选择器）\n"
            "# 用法：页面控件里写 use: pattern.<name>，可再写 locators 覆盖/补充候选。\n"
            "# 结构参考 WebTools/common/uimap.py 顶部说明。\n"
            "patterns: {}\n",
            encoding="utf-8",
            newline="\n",
        )
    doc, rows = export_scope(rec)
    return directory, doc, len(rows)


def cmd_init(args):
    for rec in _scope_list(args):
        directory, doc, pages = ensure_scope(rec)
        print(
            "已初始化页面控件地图：%s（%s，页面 %d）"
            % (rec.get("id"), directory, pages)
        )
    return 0


def _norm(text):
    return re.sub(r"[\s`*_（）()\[\]【】:：,，.。\-—/|]+", "", str(text or "")).lower()


def _bigrams(text):
    text = _norm(text)
    return {text[i : i + 2] for i in range(len(text) - 1)} if len(text) > 1 else {text}


def _score(query, page, control):
    q = _norm(query)
    if not q:
        return 0
    qa = _bigrams(q)
    score = 0
    for field in (
        control.get("key"),
        control.get("label"),
        control.get("when"),
        control.get("step"),
    ):
        text = _norm(field)
        if not text:
            continue
        if q == text or q in text or text in q:
            score += 60
        ha = _bigrams(text)
        if qa and ha:
            score += int(40 * (2 * len(qa & ha) / (len(qa) + len(ha))))
    for field in (page.get("title"), page.get("page_id"), page.get("route")):
        text = _norm(field)
        if not text:
            continue
        if q in text:
            score += 25
        ha = _bigrams(text)
        if qa and ha:
            score += int(15 * (2 * len(qa & ha) / (len(qa) + len(ha))))
    return score


def cmd_list(args):
    for rec in _scope_list(args):
        pages = sorted(load_pages(rec), key=lambda p: str(p.get("page_id") or ""))
        if getattr(args, "all", False):
            print("== %s（%s）" % (rec["id"], rec["name"]))
        if not pages:
            print("（无页面，目录：%s）" % ui_map_dir(rec))
            continue
        for page in pages:
            controls = page.get("controls") or []
            drafts = sum(
                1
                for c in controls
                if isinstance(c, dict) and c.get("status") == "draft"
            )
            print(
                "%-28s %-6s 控件 %2d（草稿 %d）  %s  %s"
                % (
                    page.get("page_id", ""),
                    page.get("status", "active"),
                    len(controls),
                    drafts,
                    page.get("verified", "-"),
                    page.get("title", ""),
                )
            )
    return 0


def cmd_get(args):
    rec = _scope_list(args)[0]
    page = load_page(args.page_id, rec)
    page = {k: v for k, v in page.items() if k != "_file"}
    if args.json:
        print(json.dumps(page, ensure_ascii=False, indent=2, default=str))
    else:
        print(
            yaml.safe_dump(
                page,
                allow_unicode=True,
                sort_keys=False,
                default_flow_style=False,
                width=1000,
            )
        )
    return 0


def cmd_find(args):
    results = []
    for rec in _scope_list(args):
        for page in load_pages(rec):
            for control in page.get("controls") or []:
                if not isinstance(control, dict):
                    continue
                if (
                    getattr(args, "only_verified", False)
                    and control.get("status", "verified") != "verified"
                ):
                    continue
                score = _score(args.query, page, control)
                if score <= 0:
                    continue
                results.append((score, rec, page, control))
    results.sort(key=lambda x: (-x[0], str(x[2].get("page_id")), str(x[3].get("key"))))
    if not results:
        print("（未命中控件；可用 explore/uimap.py list 查看已有页面）")
        return 1
    for score, rec, page, control in results[: args.limit]:
        print(
            "[%3d] %s / %s  %s（%s）"
            % (
                score,
                page.get("page_id"),
                control.get("key"),
                control.get("label", ""),
                control.get("kind", ""),
            )
        )
        print("      主定位器: %s" % _primary_locator(control))
        locs = control.get("locators") or []
        if len(locs) > 1:
            for loc in locs[1:]:
                if isinstance(loc, dict):
                    print("      兜底    : %s" % loc.get("sel", ""))
        extra = []
        if control.get("when"):
            extra.append("条件=" + str(control["when"]))
        if control.get("action"):
            extra.append("动作=" + str(control["action"]))
        if control.get("step"):
            extra.append("步骤=" + str(control["step"]))
        extra.append("状态=" + str(control.get("status", "verified")))
        print("      " + "  ".join(extra))
    return 0


def cmd_add_page(args):
    rec = _scope_list(args)[0]
    if find_page_file(args.page_id, rec):
        raise SystemExit("页面已存在：%s" % args.page_id)
    if not PAGE_ID_RE.match(args.page_id):
        raise SystemExit(
            "page_id 非法：%s（需形如 contract.create[.页签]）" % args.page_id
        )
    envs = [x.strip() for x in (args.env or "").split(",") if x.strip()]
    page = {
        "page_id": args.page_id,
        "module": args.module,
        "title": args.title,
        "route": args.route,
        "env": envs or ["uat"],
        "status": args.status,
        "verified": args.verified or _today(),
    }
    if args.kb_refs:
        page["kb_refs"] = [x.strip() for x in args.kb_refs.split(",") if x.strip()]
    if args.state_detect:
        page["state_detect"] = [
            x.strip() for x in args.state_detect.split(",") if x.strip()
        ]
    page["controls"] = []
    save_page(page, rec)
    print(
        "已创建页面 %s -> %s"
        % (args.page_id, ui_map_dir(rec) / ("%s.yaml" % args.page_id))
    )
    return 0


def cmd_add_control(args):
    rec = _scope_list(args)[0]
    page = load_page(args.page_id, rec)
    controls = page.get("controls")
    if controls is None:
        controls = []
    if not isinstance(controls, list):
        raise SystemExit("%s: controls 不是列表" % args.page_id)
    for c in controls:
        if isinstance(c, dict) and c.get("key") == args.key:
            raise SystemExit(
                "控件已存在：%s.%s（用 promote 更新，不要重复新增）"
                % (args.page_id, args.key)
            )
    if not CONTROL_KEY_RE.match(args.key):
        raise SystemExit("key 非法：%s（字母/数字/下划线/点）" % args.key)
    if args.kind not in KINDS:
        raise SystemExit("kind 非法：%s（可选 %s）" % (args.kind, "/".join(KINDS)))
    if args.action not in ACTIONS:
        raise SystemExit(
            "action 非法：%s（可选 %s）" % (args.action, "/".join(ACTIONS))
        )
    if args.status not in CONTROL_STATUSES:
        raise SystemExit(
            "status 非法：%s（可选 %s）" % (args.status, "/".join(CONTROL_STATUSES))
        )
    verified = args.verified or _today()
    if not _parse_date(verified):
        raise SystemExit("verified 非 YYYY-MM-DD：%s" % verified)
    locators = [
        {"sel": sel.strip(), "verified": verified}
        for sel in (args.locator or [])
        if sel.strip()
    ]
    if not locators:
        raise SystemExit("至少提供一个 --locator")
    control = {
        "key": args.key,
        "label": args.label,
        "kind": args.kind,
        "action": args.action,
    }
    if args.when:
        control["when"] = args.when
    control["locators"] = locators
    if args.value_ref:
        control["value_ref"] = args.value_ref
    if args.post_wait:
        control["post_wait"] = args.post_wait
    if args.step:
        control["step"] = args.step
    if args.kb_refs:
        control["kb_refs"] = [x.strip() for x in args.kb_refs.split(",") if x.strip()]
    if args.pitfall:
        control["pitfalls"] = [{"text": t.strip()} for t in args.pitfall if t.strip()]
    control["status"] = args.status
    control["verified"] = verified
    controls.append(control)
    page["controls"] = controls
    save_page(page, rec)
    print(
        "已新增控件 %s.%s（定位器 %d 个，状态 %s）"
        % (args.page_id, args.key, len(locators), args.status)
    )
    return 0


def cmd_promote(args):
    rec = _scope_list(args)[0]
    page = load_page(args.page_id, rec)
    target = None
    for c in page.get("controls") or []:
        if isinstance(c, dict) and c.get("key") == args.key:
            target = c
            break
    if not target:
        raise SystemExit("找不到控件：%s.%s" % (args.page_id, args.key))
    verified = args.verified or _today()
    if not _parse_date(verified):
        raise SystemExit("verified 非 YYYY-MM-DD：%s" % verified)
    if args.locator:
        new_locs = [
            {"sel": s.strip(), "verified": verified} for s in args.locator if s.strip()
        ]
        target["locators"] = new_locs + [
            loc for loc in (target.get("locators") or []) if isinstance(loc, dict)
        ]
    else:
        for loc in target.get("locators") or []:
            if isinstance(loc, dict):
                loc["verified"] = verified
    target["status"] = "verified"
    target["verified"] = verified
    save_page(page, rec)
    print("已提升 %s.%s -> verified（%s）" % (args.page_id, args.key, verified))
    return 0


def cmd_add_dialog(args):
    rec = _scope_list(args)[0]
    page = load_page(args.page_id, rec)
    dialogs = page.get("dialogs")
    if dialogs is None:
        dialogs = []
    if not isinstance(dialogs, list):
        raise SystemExit("%s: dialogs 不是列表" % args.page_id)
    for d in dialogs:
        if isinstance(d, dict) and d.get("key") == args.key:
            raise SystemExit("弹窗已存在：%s.dialogs.%s" % (args.page_id, args.key))
    if not args.detect:
        raise SystemExit("--detect 不能为空")
    actions = {}
    for spec in args.action or []:
        if "=" not in spec:
            raise SystemExit(
                "--action 格式应为 name=locator（可加 ;force=true）：%s" % spec
            )
        name, rest = spec.split("=", 1)
        force = False
        if ";force=true" in rest:
            rest, force = rest.replace(";force=true", ""), True
        name, locator = name.strip(), rest.strip()
        if not name or not locator:
            raise SystemExit("--action 格式非法：%s" % spec)
        item = {"locator": locator}
        if force:
            item["force"] = True
        actions[name] = item
    if not actions:
        raise SystemExit("至少提供一个 --action")
    dialog = {"key": args.key, "detect": args.detect, "actions": actions}
    if args.trigger:
        dialog["trigger"] = args.trigger
    dialogs.append(dialog)
    page["dialogs"] = dialogs
    save_page(page, rec)
    print("已新增弹窗 %s.%s（动作 %d 个）" % (args.page_id, args.key, len(actions)))
    return 0


def cmd_add_transition(args):
    rec = _scope_list(args)[0]
    page = load_page(args.page_id, rec)
    transitions = page.get("transitions")
    if transitions is None:
        transitions = []
    if not isinstance(transitions, list):
        raise SystemExit("%s: transitions 不是列表" % args.page_id)
    for t in transitions:
        if (
            isinstance(t, dict)
            and t.get("event") == args.event
            and t.get("to") == args.to
        ):
            raise SystemExit(
                "跳转已存在：%s %s -> %s" % (args.page_id, args.event, args.to)
            )
    item = {"event": args.event, "to": args.to}
    if args.evidence:
        item["evidence"] = args.evidence
    transitions.append(item)
    page["transitions"] = transitions
    save_page(page, rec)
    print("已记录跳转 %s: %s -> %s" % (args.page_id, args.event, args.to))
    return 0


def cmd_validate(args):
    any_bad = False
    for rec in _scope_list(args):
        errors, warnings, stats = validate_scope(rec, days=args.days)
        if getattr(args, "all", False):
            print("== %s（%s）" % (rec["id"], rec["name"]))
        for e in errors:
            print("  [错误] %s" % e)
        for w in warnings:
            print("  [提示] %s" % w)
        print(
            "  页面 %d ｜ 控件 %d（已验证 %d / 草稿 %d / 超期 %d）"
            % (
                stats["pages"],
                stats["controls"],
                stats["verified"],
                stats["draft"],
                stats["stale"],
            )
        )
        if errors:
            any_bad = True
            print("  结论：未通过（%d 个错误）" % len(errors))
        else:
            print("  结论：通过")
    return 1 if (any_bad and args.strict) else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="页面控件地图（UI Map）工具")
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add_scope(p, all_flag=False):
        p.add_argument("--scope", default=None, help="知识库 scope（默认配置默认库）")
        if all_flag:
            p.add_argument("--all", action="store_true", help="遍历全部知识库")

    p = sub.add_parser("list", help="列出页面与控件数")
    add_scope(p, all_flag=True)
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("init", help="确保知识库具备 ui-map 骨架（可重复执行）")
    add_scope(p, all_flag=True)
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("get", help="查看单个页面定义")
    p.add_argument("page_id")
    p.add_argument("--json", action="store_true")
    add_scope(p)
    p.set_defaults(func=cmd_get)

    p = sub.add_parser("find", help="按意图检索控件")
    p.add_argument("--query", required=True)
    p.add_argument("--limit", type=int, default=10)
    p.add_argument("--only-verified", action="store_true")
    add_scope(p, all_flag=True)
    p.set_defaults(func=cmd_find)

    p = sub.add_parser("add-page", help="新增页面骨架（唯一写入入口）")
    p.add_argument("page_id")
    p.add_argument("--title", required=True)
    p.add_argument("--module", required=True)
    p.add_argument("--route", required=True)
    p.add_argument("--env", default="uat,sit")
    p.add_argument("--status", default="active", choices=PAGE_STATUSES)
    p.add_argument("--verified", default=None)
    p.add_argument("--kb-refs", default="")
    p.add_argument("--state-detect", default="")
    add_scope(p)
    p.set_defaults(func=cmd_add_page)

    p = sub.add_parser("add-control", help="给页面新增控件（重复 key 拒绝）")
    p.add_argument("page_id")
    p.add_argument("--key", required=True)
    p.add_argument("--label", required=True)
    p.add_argument("--kind", required=True)
    p.add_argument("--action", required=True)
    p.add_argument(
        "--locator", action="append", default=[], help="可重复，按优先级从高到低"
    )
    p.add_argument("--when", default="")
    p.add_argument("--value-ref", default="")
    p.add_argument("--post-wait", default="")
    p.add_argument("--step", default="")
    p.add_argument("--kb-refs", default="")
    p.add_argument("--pitfall", action="append", default=[])
    p.add_argument("--status", default="verified", choices=CONTROL_STATUSES)
    p.add_argument("--verified", default=None)
    add_scope(p)
    p.set_defaults(func=cmd_add_control)

    p = sub.add_parser("promote", help="把控件标为已验证（可写入实测定位器）")
    p.add_argument("page_id")
    p.add_argument("--key", required=True)
    p.add_argument("--locator", action="append", default=[])
    p.add_argument("--verified", default=None)
    add_scope(p)
    p.set_defaults(func=cmd_promote)

    p = sub.add_parser("add-dialog", help="给页面新增弹窗处理定义")
    p.add_argument("page_id")
    p.add_argument("--key", required=True)
    p.add_argument("--detect", required=True)
    p.add_argument("--trigger", default="")
    p.add_argument(
        "--action", action="append", default=[], help="name=locator（可加 ;force=true）"
    )
    add_scope(p)
    p.set_defaults(func=cmd_add_dialog)

    p = sub.add_parser("add-transition", help="记录页面跳转（仅记录，不驱动执行）")
    p.add_argument("page_id")
    p.add_argument("--event", required=True)
    p.add_argument("--to", required=True)
    p.add_argument("--evidence", default="")
    add_scope(p)
    p.set_defaults(func=cmd_add_transition)

    p = sub.add_parser("validate", help="校验页面地图（结构/查重/KB引用/超期）")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--strict", action="store_true")
    add_scope(p, all_flag=True)
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("export", help="生成 08-页面控件地图.md 与 _index.yaml")
    p.add_argument("--quiet", action="store_true")
    add_scope(p, all_flag=True)

    def _cmd_export(args):
        for rec in _scope_list(args):
            doc, rows = export_scope(rec)
            print("已导出 %s（页面 %d）" % (doc, len(rows)))
        return 0

    p.set_defaults(func=_cmd_export)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
