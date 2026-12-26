# -*- coding: utf-8 -*-
"""测试资产图谱（testassets）工具：功能/页面/入口/流程/影响图谱的唯一读写入口。

定位：
- 回答“系统有哪些功能、功能作用、页面地址、入口/隐藏入口、业务主链路、功能依赖关系”；
- 结构化 YAML 是唯一事实来源，Markdown/Mermaid 视图全部由本工具生成，禁止手改视图；
- 业务规则/取值/坑仍写系统知识库 01~07；控件定位器仍写各库 ui-map/（page_id 对齐）。

目录结构：
    testassets/
      00-索引.md                      # 自动生成
      _shared/                        # 跨模块页面/入口（MIP/SSO 等）
      <模块>/                         # 与知识库 scope 目录同名（合同/案件/...）
        features.yaml                 # 功能节点
        pages.yaml                    # 页面/路由节点
        entries.yaml                  # 入口边（菜单/卡片/行点击/按钮/隐藏入口）
        flows.yaml                    # 业务主链路（L1 阶段图）
        impacts.yaml                  # 功能影响边
        views/                        # 自动生成：页面路由关系图/菜单入口树/核心业务流程链路图/功能影响分析图/页面可达性分析报告
    WebTools/common/graphlib.py       # 本工具

常用命令：
    python WebTools/common/graphlib.py init --all
    python WebTools/common/graphlib.py validate --strict --all
    python WebTools/common/graphlib.py list --all
    python WebTools/common/graphlib.py find --query "档案管理员撤回"
    python WebTools/common/graphlib.py get contract.detail
    python WebTools/common/graphlib.py related --feature F_CONTRACT_CREATE
    python WebTools/common/graphlib.py orphans --all
    python WebTools/common/graphlib.py reconcile --explore Log/explore/xxx.json --scope contract [--write-draft]
    python WebTools/common/frontscan.py --repo D:/code/glegal-web --scope contract [--write]   # 前端仓库静态扫描对账（新页面/菜单边标 partial）
    python WebTools/common/graphlib.py render --all
    python WebTools/common/graphlib.py add-page ... / add-feature ... / add-entry ... / verify <id> --evidence ...

数据约定：
- page_id 形如 `contract.create`，与 ui-map 页面 ID 对齐；feature_id `F_...`；flow_id `FLOW_...`；
- 节点/边状态：verified / partial / hypothesis / candidate / deprecated；
- verified 必须带 evidence（explore 日期 / CASE-ID / KB-ID / 运行时观测），否则校验失败；
- 过期条目（默认 30 天未验证）只提示不自动改状态，需重新核对后 verify。
"""

import argparse
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlparse

try:
    import yaml
    from . import kb
    from .config import project_root
except ImportError:  # 允许 python WebTools/common/graphlib.py 直接运行
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    import yaml
    from common import kb
    from common.config import project_root

ASSET_DIR = "testassets"
SHARED = "_shared"
VIEWS_DIR = "views"
INDEX_DOC = "00-索引.md"

KINDS = ("features", "pages", "entries", "flows", "impacts")
FILE_OF = {
    "features": "features.yaml",
    "pages": "pages.yaml",
    "entries": "entries.yaml",
    "flows": "flows.yaml",
    "impacts": "impacts.yaml",
}
KEY_OF = {
    "features": "features",
    "pages": "pages",
    "entries": "entries",
    "flows": "flows",
    "impacts": "impacts",
}

PAGE_ID_RE = re.compile(r"^[a-z][a-z0-9]*(\.[a-z0-9][a-z0-9_-]*)+$")
FEATURE_ID_RE = re.compile(r"^F_[A-Z0-9_]+$")
FLOW_ID_RE = re.compile(r"^FLOW_[A-Z0-9_]+$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
KB_ID_RE = re.compile(r"KB-\d{8}-\d{3}")
CASE_ID_RE = re.compile(r"CASE-[A-Z0-9]+-[A-Z0-9]+-\d{3}")

NODE_STATUSES = ("verified", "partial", "hypothesis", "candidate", "deprecated")
ENTRY_KINDS = (
    "menu",
    "card",
    "row_click",
    "button",
    "tab",
    "redirect",
    "hidden",
    "external",
)
VISIBILITIES = ("normal", "role_restricted", "state_only", "hidden", "unknown")
PAGE_STATES = ("active", "candidate", "deprecated")
IMPACT_TYPES = (
    "depends_on",
    "shares_field",
    "shares_api",
    "same_entry",
    "upstream",
    "related",
)


def root():
    return project_root()


def asset_root():
    return root() / ASSET_DIR


def module_dir(module):
    return asset_root() / module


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
    return bool(parsed) and (date.today() - parsed).days > days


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


def load_table(module, kind):
    data = _read_yaml(module_dir(module) / FILE_OF[kind], {}) or {}
    if not isinstance(data, dict):
        return []
    rows = data.get(KEY_OF[kind])
    return rows if isinstance(rows, list) else []


def save_table(module, kind, rows):
    _write_yaml(module_dir(module) / FILE_OF[kind], {KEY_OF[kind]: rows})


def all_modules():
    base = asset_root()
    if not base.exists():
        return []
    return sorted(
        p.name
        for p in base.iterdir()
        if p.is_dir() and p.name not in (VIEWS_DIR, "__pycache__") and p.name != SHARED
    ) + ([SHARED] if (base / SHARED).exists() else [])


def ensure_module(module):
    """确保模块图谱骨架存在（供 kb.py init / caselib.py new-module 自动调用）。"""
    directory = module_dir(module)
    directory.mkdir(parents=True, exist_ok=True)
    created = []
    for kind in KINDS:
        path = directory / FILE_OF[kind]
        if not path.exists():
            _write_yaml(path, {KEY_OF[kind]: []})
            created.append(FILE_OF[kind])
    render_module(module)
    render_root_index()
    return directory, created


def ensure_shared():
    return ensure_module(SHARED)


def ensure_for_scope(rec):
    module = str(rec.get("dir") or rec.get("id"))
    directory, created = ensure_module(module)
    return directory, created


def module_from_scope(args):
    kb.set_scope(getattr(args, "scope", None))
    rec = kb.current_scope()
    return str(rec.get("dir") or rec.get("id"))


def target_modules(args):
    if getattr(args, "module", None):
        modules = [args.module]
    elif getattr(args, "all", False):
        modules = all_modules()
    else:
        modules = [module_from_scope(args)]
    return [m for m in modules if module_dir(m).exists()]


def _require_module(args, write=False):
    module = getattr(args, "module", None)
    if not module:
        module = module_from_scope(args)
    if write and not module_dir(module).exists():
        ensure_module(module)
    return module


def _scope_kb_ids(module):
    try:
        for rec in kb.load_registry():
            if str(rec.get("dir") or rec.get("id")) == module:
                return {e["id"] for e in kb.all_entries(rec)}
    except Exception:
        pass
    return set()


def _ui_map_pages(module):
    try:
        for rec in kb.load_registry():
            if str(rec.get("dir") or rec.get("id")) == module:
                directory = kb.scope_dir(rec) / "ui-map"
                out = {}
                if directory.exists():
                    for path in directory.glob("*.yaml"):
                        if path.name.startswith("_"):
                            continue
                        data = _read_yaml(path, {}) or {}
                        if data.get("page_id"):
                            out[data["page_id"]] = data
                return out
    except Exception:
        pass
    return {}


def _as_list(value):
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _evidence_ok(item):
    ev = item.get("evidence")
    if isinstance(ev, str):
        return bool(ev.strip())
    return isinstance(ev, list) and any(str(x).strip() for x in ev)


def _check_common(item, tag, ids, days, errors, warnings, require_verified=True):
    status = item.get("status", "verified")
    if status not in NODE_STATUSES:
        errors.append("%s: status 非法 %r" % (tag, status))
    verified = item.get("verified")
    if verified and not _parse_date(verified):
        errors.append("%s: verified 非 YYYY-MM-DD" % tag)
    elif status == "verified" and not _parse_date(verified):
        errors.append("%s: verified 状态必须填写 verified 日期" % tag)
    elif _parse_date(verified) and _stale(verified, days):
        warnings.append("%s: 超 %d 天未验证（%s）" % (tag, days, verified))
    if status == "verified" and not _evidence_ok(item):
        errors.append(
            "%s: verified 必须带 evidence（explore/CASE/KB/自然语言证据）" % tag
        )
    for ref in _as_list(item.get("kb_refs")):
        for token in KB_ID_RE.findall(str(ref)):
            if ids and token not in ids:
                errors.append("%s: kb_refs 引用不存在 %s" % (tag, token))
    for ref in _as_list(item.get("cases")):
        text = str(ref)
        if text.startswith("CASE-") and not CASE_ID_RE.match(text):
            errors.append("%s: 用例 ID 格式非法 %s" % (tag, text))


def validate_module(module, days=30):
    errors, warnings = [], []
    ids = _scope_kb_ids(module)
    features = load_table(module, "features")
    pages = load_table(module, "pages")
    entries = load_table(module, "entries")
    flows = load_table(module, "flows")
    impacts = load_table(module, "impacts")
    ui_pages = _ui_map_pages(module)

    page_ids, feature_ids, flow_ids = {}, {}, {}
    for page in pages:
        if not isinstance(page, dict):
            errors.append("%s: pages 行必须是映射" % module)
            continue
        pid = page.get("page_id")
        tag = "%s:%s" % (module, pid or "<page>")
        if not isinstance(pid, str) or not PAGE_ID_RE.match(pid):
            errors.append("%s: page_id 非法" % tag)
        elif pid in page_ids:
            errors.append("%s: page_id 重复" % tag)
        else:
            page_ids[pid] = page
        if not page.get("title"):
            errors.append("%s: 缺少 title" % tag)
        if not page.get("route"):
            errors.append("%s: 缺少 route" % tag)
        if page.get("route_pattern") and not str(page.get("route_pattern")).startswith(
            "/"
        ):
            errors.append("%s: route_pattern 需以 / 开头" % tag)
        state = page.get("state", "active")
        if state not in PAGE_STATES:
            errors.append("%s: state 非法 %r" % (tag, state))
        visibility = page.get("visibility", "normal")
        if visibility not in VISIBILITIES:
            errors.append("%s: visibility 非法 %r" % (tag, visibility))
        _check_common(page, tag, ids, days, errors, warnings)
        if pid in ui_pages:
            g_route = str(page.get("route") or "").replace("/index.html#", "#")
            u_route = str(ui_pages[pid].get("route") or "").replace("/index.html#", "#")
            if g_route and u_route and g_route != u_route:
                errors.append(
                    "%s: route 与 ui-map 不一致（graph=%s ui-map=%s）"
                    % (tag, g_route, u_route)
                )

    for feat in features:
        if not isinstance(feat, dict):
            errors.append("%s: features 行必须是映射" % module)
            continue
        fid = feat.get("feature_id")
        tag = "%s:%s" % (module, fid or "<feature>")
        if not isinstance(fid, str) or not FEATURE_ID_RE.match(fid):
            errors.append("%s: feature_id 非法（需 F_XXX）" % tag)
        elif fid in feature_ids:
            errors.append("%s: feature_id 重复" % tag)
        else:
            feature_ids[fid] = feat
        if not feat.get("name"):
            errors.append("%s: 缺少 name" % tag)
        if not feat.get("purpose"):
            errors.append("%s: 缺少 purpose（功能作用）" % tag)
        for pid in _as_list(feat.get("entry_pages")):
            if pid not in page_ids:
                errors.append("%s: entry_pages 引用不存在 %s" % (tag, pid))
        _check_common(feat, tag, ids, days, errors, warnings)
        if (
            not _as_list(feat.get("entry_pages"))
            and feat.get("status", "verified") == "verified"
        ):
            warnings.append("%s: 功能节点没有入口页面" % tag)

    feature_ref = set(feature_ids.keys())
    page_ref = set(page_ids.keys())
    for flow in flows:
        if not isinstance(flow, dict):
            errors.append("%s: flows 行必须是映射" % module)
            continue
        flid = flow.get("flow_id")
        tag = "%s:%s" % (module, flid or "<flow>")
        if not isinstance(flid, str) or not FLOW_ID_RE.match(flid):
            errors.append("%s: flow_id 非法（需 FLOW_XXX）" % tag)
        elif flid in flow_ids:
            errors.append("%s: flow_id 重复" % tag)
        else:
            flow_ids[flid] = flow
        if not flow.get("name"):
            errors.append("%s: 缺少 name" % tag)
        stages = flow.get("stages")
        if not isinstance(stages, list) or not stages:
            errors.append("%s: stages 必须是非空列表" % tag)
        if flow.get("feature_id") and flow["feature_id"] not in feature_ref:
            errors.append("%s: feature_id 引用不存在 %s" % (tag, flow["feature_id"]))
        _check_common(flow, tag, ids, days, errors, warnings)

    entry_seen = set()
    for idx, ent in enumerate(entries):
        tag = "%s:entries[%d]" % (module, idx)
        if not isinstance(ent, dict):
            errors.append("%s: 入口边必须是映射" % tag)
            continue
        if not ent.get("from") or not ent.get("to"):
            errors.append("%s: 需要 from 与 to" % tag)
            continue
        kind = ent.get("kind")
        if kind not in ENTRY_KINDS:
            errors.append("%s: kind 非法 %r" % (tag, kind))
        signature = (
            ent.get("from"),
            ent.get("to"),
            kind,
            str(ent.get("condition", "")),
        )
        if signature in entry_seen:
            errors.append(
                "%s: 入口边重复 %s -> %s" % (tag, ent.get("from"), ent.get("to"))
            )
        entry_seen.add(signature)
        to = str(ent.get("to"))
        frm = str(ent.get("from"))
        if (
            to not in page_ref
            and not to.startswith("action:")
            and not to.startswith("external:")
        ):
            errors.append("%s: to 引用不存在页面 %s" % (tag, to))
        if (
            frm not in page_ref
            and frm not in ("ROOT", "root")
            and not frm.startswith("menu:")
            and not frm.startswith("action:")
            and not frm.startswith("external:")
        ):
            errors.append("%s: from 引用不存在页面/菜单 %s" % (tag, frm))
        if kind == "hidden" and not str(ent.get("condition") or "").strip():
            errors.append("%s: hidden 入口必须写 condition（触发条件/角色/状态）" % tag)
        if ent.get("status", "verified") not in NODE_STATUSES:
            errors.append("%s: status 非法 %r" % (tag, ent.get("status")))
        if ent.get("status", "verified") == "verified" and not _evidence_ok(ent):
            errors.append("%s: verified 入口必须带 evidence" % tag)
        if ent.get("verified") and not _parse_date(ent["verified"]):
            errors.append("%s: verified 非 YYYY-MM-DD" % tag)
        for ref in _as_list(ent.get("kb_refs")):
            for token in KB_ID_RE.findall(str(ref)):
                if ids and token not in ids:
                    errors.append("%s: kb_refs 引用不存在 %s" % (tag, token))

    for imp in impacts:
        if not isinstance(imp, dict):
            errors.append("%s: impacts 行必须是映射" % module)
            continue
        tag = "%s:impact[%s->%s]" % (module, imp.get("from"), imp.get("to"))
        if imp.get("from") not in feature_ref:
            errors.append("%s: from 功能不存在" % tag)
        if imp.get("to") not in feature_ref:
            errors.append("%s: to 功能不存在" % tag)
        if imp.get("from") == imp.get("to"):
            errors.append("%s: 不允许自环" % tag)
        if imp.get("type") not in IMPACT_TYPES:
            errors.append("%s: type 非法 %r" % (tag, imp.get("type")))
        if imp.get("status", "hypothesis") not in NODE_STATUSES:
            errors.append("%s: status 非法 %r" % (tag, imp.get("status")))
        if imp.get("status") == "verified" and (
            not _evidence_ok(imp) or not str(imp.get("basis") or "").strip()
        ):
            errors.append("%s: verified 影响边必须有 basis 与 evidence" % tag)
        if imp.get("verified") and not _parse_date(imp["verified"]):
            errors.append("%s: verified 非 YYYY-MM-DD" % tag)

    stats = {
        "features": len(features),
        "pages": len(pages),
        "entries": len(entries),
        "flows": len(flows),
        "impacts": len(impacts),
    }
    return errors, warnings, stats


def _load_all(module):
    return {kind: load_table(module, kind) for kind in KINDS}


def reachability(module):
    """从根（ROOT/menu:*）按入口边遍历，返回可到达节点、页面分类与孤儿页。"""
    pages = load_table(module, "pages")
    entries = load_table(module, "entries")
    page_ids = [
        p.get("page_id") for p in pages if isinstance(p, dict) and p.get("page_id")
    ]
    page_set = set(page_ids)
    reachable = set()
    queue = []
    for ent in entries:
        if not isinstance(ent, dict):
            continue
        frm = str(ent.get("from") or "")
        if frm in ("ROOT", "root") or frm.startswith("menu:"):
            for node in (frm, str(ent.get("to") or "")):
                if node and node not in reachable:
                    reachable.add(node)
                    queue.append(node)
    while queue:
        node = queue.pop(0)
        for ent in entries:
            if not isinstance(ent, dict):
                continue
            if str(ent.get("from") or "") == node:
                to = str(ent.get("to") or "")
                if to and to not in reachable:
                    reachable.add(to)
                    queue.append(to)
    incoming = {pid: [] for pid in page_ids}
    for ent in entries:
        if isinstance(ent, dict) and ent.get("to") in incoming:
            incoming[ent["to"]].append(ent)
    result = {
        "reachable_pages": [],
        "orphan_pages": [],
        "hidden_only_pages": [],
        "in_page_pages": [],
    }
    for pid in page_ids:
        page = next((p for p in pages if p.get("page_id") == pid), {})
        if page.get("state") == "deprecated":
            continue
        ins = incoming.get(pid, [])
        if pid in reachable:
            if any(
                str(e.get("from", "")).startswith("menu:")
                or e.get("from") in ("ROOT", "root")
                for e in ins
            ):
                result["reachable_pages"].append(pid)
            else:
                result["in_page_pages"].append(pid)
        elif not ins:
            result["orphan_pages"].append(pid)
        elif all(e.get("kind") in ("hidden", "redirect") for e in ins):
            result["hidden_only_pages"].append(pid)
        else:
            result["orphan_pages"].append(pid)
    return result, reachable, incoming


# ------------------------- 查询 -------------------------


def _norm(text):
    return re.sub(r"[\s`*_（）()\[\]【】:：,，.。\-—/|#]+", "", str(text or "")).lower()


def _bigrams(text):
    text = _norm(text)
    return {text[i : i + 2] for i in range(len(text) - 1)} if len(text) > 1 else {text}


def _score(query, text):
    q = _norm(query)
    t = _norm(text)
    if not q or not t:
        return 0
    score = 0
    if q == t or q in t or t in q:
        score += 60
    qa, ha = _bigrams(q), _bigrams(t)
    if qa and ha:
        score += int(50 * (2 * len(qa & ha) / (len(qa) + len(ha))))
    return score


def search(module, query):
    hits = []
    data = _load_all(module)
    for page in data["pages"]:
        if not isinstance(page, dict):
            continue
        text = " ".join(
            str(page.get(k, ""))
            for k in ("page_id", "title", "route", "area", "route_pattern")
        )
        score = _score(query, text)
        if score:
            hits.append((score, "page", page.get("page_id"), page))
    for feat in data["features"]:
        if not isinstance(feat, dict):
            continue
        text = " ".join(
            str(feat.get(k, ""))
            for k in ("feature_id", "name", "purpose", "entry_pages")
        )
        score = _score(query, text)
        if score:
            hits.append((score, "feature", feat.get("feature_id"), feat))
    for ent in data["entries"]:
        if not isinstance(ent, dict):
            continue
        text = " ".join(
            str(ent.get(k, "")) for k in ("from", "to", "kind", "condition", "role")
        )
        score = _score(query, text)
        if score:
            hits.append(
                (score, "entry", "%s -> %s" % (ent.get("from"), ent.get("to")), ent)
            )
    for flow in data["flows"]:
        if not isinstance(flow, dict):
            continue
        text = " ".join(
            [str(flow.get("flow_id", "")), str(flow.get("name", ""))]
            + [str(x) for x in _as_list(flow.get("stages"))]
        )
        score = _score(query, text)
        if score:
            hits.append((score, "flow", flow.get("flow_id"), flow))
    hits.sort(key=lambda x: (-x[0], str(x[1]), str(x[2])))
    return hits


def _fmt_node(kind, ident, node):
    if kind == "page":
        return "%-30s %s  route=%s  visibility=%s  state=%s  [%s]" % (
            ident,
            node.get("title", ""),
            node.get("route", ""),
            node.get("visibility", "normal"),
            node.get("state", "active"),
            node.get("status", "verified"),
        )
    if kind == "feature":
        return "%-24s %s  作用=%s  入口=%s  用例=%s  [%s]" % (
            ident,
            node.get("name", ""),
            node.get("purpose", ""),
            ",".join(_as_list(node.get("entry_pages"))) or "-",
            ",".join(_as_list(node.get("cases"))) or "-",
            node.get("status", "verified"),
        )
    if kind == "entry":
        return "%s -> %s  kind=%s  条件=%s" % (
            node.get("from"),
            node.get("to"),
            node.get("kind"),
            node.get("condition", ""),
        )
    if kind == "flow":
        return "%-28s %s  stages=%s" % (
            ident,
            node.get("name", ""),
            " -> ".join(str(s) for s in _as_list(node.get("stages"))),
        )
    return "%s %s" % (ident, node)


def cmd_list(args):
    for module in target_modules(args):
        data = _load_all(module)
        print(
            "== %s（功能 %d ｜ 页面 %d ｜ 入口 %d ｜ 流程 %d ｜ 影响 %d）"
            % (
                module,
                len(data["features"]),
                len(data["pages"]),
                len(data["entries"]),
                len(data["flows"]),
                len(data["impacts"]),
            )
        )
        for feat in data["features"]:
            if isinstance(feat, dict):
                print("  " + _fmt_node("feature", feat.get("feature_id"), feat))
        for page in data["pages"]:
            if isinstance(page, dict):
                print("  " + _fmt_node("page", page.get("page_id"), page))
    return 0


def cmd_find(args):
    total = 0
    for module in target_modules(args):
        hits = search(module, args.query)
        if not hits:
            continue
        if getattr(args, "all", False):
            print("== %s" % module)
        for score, kind, ident, node in hits[: args.limit]:
            total += 1
            print("[%3d] %-7s %s" % (score, kind, _fmt_node(kind, ident, node)))
            if kind == "page":
                print(
                    "      入口: "
                    + (
                        "; ".join(
                            "%s(%s)" % (e.get("from"), e.get("kind"))
                            for e in load_table(module, "entries")
                            if isinstance(e, dict) and e.get("to") == ident
                        )
                        or "无"
                    )
                )
            elif kind == "feature":
                print(
                    "      相关KB: %s  证据: %s"
                    % (
                        ",".join(str(x) for x in _as_list(node.get("kb_refs"))) or "-",
                        node.get("evidence", "-"),
                    )
                )
    if not total:
        print("（未命中图谱节点；可先 graphlib.py list / reconcile 补图）")
        return 1
    return 0


def _find_node(module, ident):
    data = _load_all(module)
    for page in data["pages"]:
        if isinstance(page, dict) and page.get("page_id") == ident:
            return "page", page
    for feat in data["features"]:
        if isinstance(feat, dict) and feat.get("feature_id") == ident:
            return "feature", feat
    for flow in data["flows"]:
        if isinstance(flow, dict) and flow.get("flow_id") == ident:
            return "flow", flow
    for ent in data["entries"]:
        if isinstance(ent, dict) and ident in (ent.get("to"), ent.get("from")):
            return "entry", ent
    return None, None


def cmd_get(args):
    modules = target_modules(args)
    for module in modules:
        kind, node = _find_node(module, args.ident)
        if not node:
            continue
        print("== %s [%s] %s" % (module, kind, args.ident))
        print(
            yaml.safe_dump(
                node,
                allow_unicode=True,
                sort_keys=False,
                default_flow_style=False,
                width=1000,
            )
        )
        if kind == "page":
            print("-- 入口 --")
            for ent in load_table(module, "entries"):
                if isinstance(ent, dict) and ent.get("to") == args.ident:
                    print("  " + _fmt_node("entry", "", ent))
            print("-- 出边（操作/跳转） --")
            for ent in load_table(module, "entries"):
                if isinstance(ent, dict) and ent.get("from") == args.ident:
                    print("  " + _fmt_node("entry", "", ent))
            print("-- 所属功能 --")
            for feat in load_table(module, "features"):
                if isinstance(feat, dict) and args.ident in _as_list(
                    feat.get("entry_pages")
                ):
                    print("  " + _fmt_node("feature", feat.get("feature_id"), feat))
        elif kind == "feature":
            print("-- 关联功能（功能影响分析图） --")
            for imp in load_table(module, "impacts"):
                if not isinstance(imp, dict):
                    continue
                if imp.get("from") == args.ident:
                    print(
                        "  -> %s [%s/%s] %s"
                        % (
                            imp.get("to"),
                            imp.get("type"),
                            imp.get("status"),
                            imp.get("basis", ""),
                        )
                    )
                if imp.get("to") == args.ident:
                    print(
                        "  <- %s [%s/%s] %s"
                        % (
                            imp.get("from"),
                            imp.get("type"),
                            imp.get("status"),
                            imp.get("basis", ""),
                        )
                    )
            for flow in load_table(module, "flows"):
                if isinstance(flow, dict) and flow.get("feature_id") == args.ident:
                    print("  流程: " + _fmt_node("flow", flow.get("flow_id"), flow))
        return 0
    print("找不到图谱节点：%s" % args.ident)
    return 1


def cmd_related(args):
    modules = target_modules(args)
    found = False
    for module in modules:
        data = _load_all(module)
        feat = None
        page_id = args.page
        feature_id = args.feature
        if feature_id:
            feat = next(
                (
                    f
                    for f in data["features"]
                    if isinstance(f, dict) and f.get("feature_id") == feature_id
                ),
                None,
            )
            if not feat:
                continue
            found = True
            print("== %s / %s %s" % (module, feature_id, feat.get("name", "")))
            print("  作用: %s" % feat.get("purpose", ""))
            print("  入口页面: %s" % ",".join(_as_list(feat.get("entry_pages"))))
            print("  关联用例: %s" % ",".join(_as_list(feat.get("cases"))))
            print("  影响功能:")
            for imp in data["impacts"]:
                if isinstance(imp, dict) and imp.get("from") == feature_id:
                    print(
                        "    -> %s [%s/%s] %s"
                        % (
                            imp.get("to"),
                            imp.get("type"),
                            imp.get("status"),
                            imp.get("basis", ""),
                        )
                    )
            for flow in data["flows"]:
                if isinstance(flow, dict) and flow.get("feature_id") == feature_id:
                    print(
                        "  流程: %s stages=%s"
                        % (
                            flow.get("flow_id"),
                            " -> ".join(str(s) for s in _as_list(flow.get("stages"))),
                        )
                    )
            for page in data["pages"]:
                if isinstance(page, dict) and page.get("page_id") in _as_list(
                    feat.get("entry_pages")
                ):
                    print(
                        "  页面: %s %s route=%s"
                        % (page.get("page_id"), page.get("title"), page.get("route"))
                    )
                    for ent in data["entries"]:
                        if isinstance(ent, dict) and ent.get("from") == page.get(
                            "page_id"
                        ):
                            print("    出边: " + _fmt_node("entry", "", ent))
        elif page_id:
            page = next(
                (
                    p
                    for p in data["pages"]
                    if isinstance(p, dict) and p.get("page_id") == page_id
                ),
                None,
            )
            if not page:
                continue
            found = True
            print("== %s / page %s %s" % (module, page_id, page.get("title", "")))
            print(
                "  路由: %s  visibility=%s"
                % (page.get("route"), page.get("visibility", "normal"))
            )
            for ent in data["entries"]:
                if isinstance(ent, dict) and ent.get("to") == page_id:
                    print("  入口: " + _fmt_node("entry", "", ent))
                elif isinstance(ent, dict) and ent.get("from") == page_id:
                    print("  出边: " + _fmt_node("entry", "", ent))
            for feat in data["features"]:
                if isinstance(feat, dict) and page_id in _as_list(
                    feat.get("entry_pages")
                ):
                    print(
                        "  功能: %s %s 用例=%s"
                        % (
                            feat.get("feature_id"),
                            feat.get("name", ""),
                            ",".join(_as_list(feat.get("cases"))) or "-",
                        )
                    )
            for flow in data["flows"]:
                if isinstance(flow, dict) and page_id in _as_list(
                    flow.get("entry_pages")
                ):
                    print("  流程: %s" % flow.get("flow_id"))
    if not found:
        print("未找到相关功能/页面")
        return 1
    return 0


def cmd_orphans(args):
    for module in target_modules(args):
        result, _reachable, _incoming = reachability(module)
        print("== %s" % module)
        for label, key in (
            ("菜单/根可达", "reachable_pages"),
            ("页面内可达", "in_page_pages"),
            ("仅隐藏入口", "hidden_only_pages"),
            ("孤立/不可达", "orphan_pages"),
        ):
            items = result[key]
            print("  %-10s %d  %s" % (label, len(items), ", ".join(items) or "-"))
    return 0


# ------------------------- 渲染视图 -------------------------


def _mermaid_id(text):
    return re.sub(r"[^0-9A-Za-z_]", "_", str(text))


def _mermaid_escape(text):
    return str(text or "").replace('"', "'").replace("\n", " ")


def render_module(module):
    directory = module_dir(module)
    views = directory / VIEWS_DIR
    views.mkdir(parents=True, exist_ok=True)
    data = _load_all(module)
    pages = [p for p in data["pages"] if isinstance(p, dict)]
    features = [f for f in data["features"] if isinstance(f, dict)]
    entries = [e for e in data["entries"] if isinstance(e, dict)]
    flows = [f for f in data["flows"] if isinstance(f, dict)]
    impacts = [i for i in data["impacts"] if isinstance(i, dict)]
    page_ids = {p.get("page_id") for p in pages}
    result, _reachable, _incoming = reachability(module)

    # 1) 页面路由关系图
    lines = [
        "# 页面路由关系图（%s）" % module,
        "",
        "> 自动生成，勿手改；源：pages.yaml / entries.yaml。虚线=隐藏/状态型入口。",
        "",
    ]
    lines.append("```mermaid")
    lines.append("flowchart LR")
    areas = {}
    for p in pages:
        if p.get("state") == "deprecated":
            continue
        areas.setdefault(str(p.get("area") or "其他"), []).append(p)
    for ai, (area, plist) in enumerate(areas.items()):
        lines.append('  subgraph A%d["%s"]' % (ai, _mermaid_escape(area)))
        for p in plist:
            pid = _mermaid_id(p.get("page_id"))
            lines.append(
                '    %s["%s"]'
                % (
                    pid,
                    _mermaid_escape("%s %s" % (p.get("page_id"), p.get("title", ""))),
                )
            )
        lines.append("  end")
    lines.append('  ROOT(["ROOT/菜单"])')
    for e in entries:
        to = str(e.get("to", ""))
        if to not in page_ids:
            continue
        frm = str(e.get("from", ""))
        if frm in ("ROOT", "root") or frm.startswith("menu:"):
            src = "ROOT"
        elif frm in page_ids:
            src = _mermaid_id(frm)
        else:
            continue
        arrow = (
            "-.->"
            if e.get("kind") in ("hidden", "redirect")
            or e.get("visibility") == "hidden"
            else "-->"
        )
        label = _mermaid_escape(e.get("condition") or e.get("kind") or "")
        lines.append('  %s %s|"%s"| %s' % (src, arrow, label, _mermaid_id(to)))
    lines.append("```")
    lines.append("")
    lines.append("## 页面资产清单")
    lines.append("")
    lines.append("| 页面ID | 页面名称 | 路由 | 业务域 | 可见性 | 状态 | 最近验证 |")
    lines.append("|---|---|---|---|---|---|---|")
    for p in pages:
        lines.append(
            "| %s | %s | `%s` | %s | %s | %s | %s |"
            % (
                p.get("page_id"),
                p.get("title", ""),
                p.get("route", ""),
                p.get("area", ""),
                p.get("visibility", "normal"),
                p.get("state", "active"),
                p.get("verified", ""),
            )
        )
    lines.append("")
    (views / "页面路由关系图.md").write_text(
        "\n".join(lines), encoding="utf-8", newline="\n"
    )

    # 2) 菜单入口树
    tree = {}
    for e in entries:
        frm = str(e.get("from", ""))
        if not frm.startswith("menu:"):
            continue
        parts = [x for x in re.split(r"[/>→]+", frm[len("menu:") :]) if x.strip()]
        node = tree
        for part in parts:
            node = node.setdefault(part.strip(), {"__to__": []})
        node["__to__"].append((e.get("to"), e.get("kind"), e.get("condition", "")))

    def walk(node, depth, buf):
        for name in sorted(node.keys()):
            if name == "__to__":
                continue
            buf.append("%s- %s" % ("  " * depth, name))
            for to, kind, cond in node[name].get("__to__", []):
                buf.append(
                    "%s  → `%s`（%s%s）"
                    % ("  " * depth, to, kind, "；" + cond if cond else "")
                )
            walk(node[name], depth + 1, buf)

    mlines = [
        "# 菜单入口树（%s）" % module,
        "",
        "> 自动生成，勿手改；源：entries.yaml 中 `menu:` 入口。",
        "",
    ]
    walk(tree, 0, mlines)
    if len(mlines) == 4:
        mlines.append("（暂无菜单入口记录）")
    (views / "菜单入口树.md").write_text(
        "\n".join(mlines) + "\n", encoding="utf-8", newline="\n"
    )

    # 3) 核心业务流程链路图
    flines = [
        "# 核心业务流程链路图（%s）" % module,
        "",
        "> 自动生成，勿手改；源：flows.yaml。",
        "",
    ]
    for flow in flows:
        flines.append("## %s %s" % (flow.get("flow_id"), flow.get("name", "")))
        flines.append("")
        flines.append("```mermaid")
        flines.append("flowchart LR")
        stages = [str(s) for s in _as_list(flow.get("stages"))]
        ids = []
        for idx, stage in enumerate(stages):
            nid = "S%d" % idx
            ids.append(nid)
            flines.append('  %s["%s"]' % (nid, _mermaid_escape(stage)))
        for a, b in zip(ids, ids[1:]):
            flines.append("  %s --> %s" % (a, b))
        flines.append("```")
        flines.append("")
        if flow.get("feature_id"):
            flines.append("- 关联功能：%s" % flow.get("feature_id"))
        if flow.get("stage_refs"):
            flines.append("- 细节引用：%s" % flow.get("stage_refs"))
        flines.append(
            "- 状态：%s ｜ 验证：%s ｜ 证据：%s"
            % (
                flow.get("status", "verified"),
                flow.get("verified", "-"),
                flow.get("evidence", "-"),
            )
        )
        flines.append("")
    if not flows:
        flines.append("（暂无流程记录）")
    (views / "核心业务流程链路图.md").write_text(
        "\n".join(flines) + "\n", encoding="utf-8", newline="\n"
    )

    # 4) 功能影响分析图
    ilines = [
        "# 功能影响分析图（%s）" % module,
        "",
        "> 自动生成，勿手改；源：impacts.yaml。实线=已验证，虚线=待验证假设。",
        "",
    ]
    if impacts:
        names = {f.get("feature_id"): f.get("name", "") for f in features}
        ilines.append("```mermaid")
        ilines.append("flowchart LR")
        for feat in features:
            fid = _mermaid_id(feat.get("feature_id"))
            ilines.append(
                '  %s["%s"]'
                % (
                    fid,
                    _mermaid_escape(
                        "%s %s" % (feat.get("feature_id"), feat.get("name", ""))
                    ),
                )
            )
        for imp in impacts[:60]:
            src = _mermaid_id(imp.get("from"))
            dst = _mermaid_id(imp.get("to"))
            arrow = (
                "-->|%s|" % _mermaid_escape(imp.get("type"))
                if imp.get("status") == "verified"
                else "-.->|%s|" % _mermaid_escape(imp.get("type"))
            )
            ilines.append("  %s %s %s" % (src, arrow, dst))
        ilines.append("```")
        ilines.append("")
        ilines.append("| 源节点 | 目标节点 | 影响关系 | 状态 | 依据 |")
        ilines.append("|---|---|---|---|---|")
        for imp in impacts:
            ilines.append(
                "| %s（%s） | %s（%s） | %s | %s | %s |"
                % (
                    imp.get("from"),
                    names.get(imp.get("from"), ""),
                    imp.get("to"),
                    names.get(imp.get("to"), ""),
                    imp.get("type"),
                    imp.get("status", "hypothesis"),
                    imp.get("basis", ""),
                )
            )
    else:
        ilines.append("（暂无影响边记录）")
    (views / "功能影响分析图.md").write_text(
        "\n".join(ilines) + "\n", encoding="utf-8", newline="\n"
    )

    # 5) 页面可达性分析报告
    olines = [
        "# 页面可达性分析报告（%s）" % module,
        "",
        "> 自动生成，勿手改；可达性根节点=ROOT 与 menu:* 菜单入口。",
        "",
    ]
    sections = (
        ("菜单入口可达", result["reachable_pages"]),
        ("页面内跳转可达", result["in_page_pages"]),
        ("仅隐藏入口可达", result["hidden_only_pages"]),
        ("不可达页面（孤立页）", result["orphan_pages"]),
    )
    title_of = {p.get("page_id"): p.get("title", "") for p in pages}
    for label, ids in sections:
        olines.append("## %s（%d）" % (label, len(ids)))
        olines.append("")
        if not ids:
            olines.append("- 无")
        for pid in ids:
            olines.append("- `%s` %s" % (pid, title_of.get(pid, "")))
        olines.append("")
    stale = []
    for kind in ("pages", "features", "flows"):
        for row in data[kind]:
            if isinstance(row, dict) and row.get("status", "verified") == "verified":
                if row.get("verified") and _stale(row.get("verified"), 30):
                    stale.append(
                        "%s:%s（%s）"
                        % (
                            kind,
                            row.get("page_id")
                            or row.get("feature_id")
                            or row.get("flow_id"),
                            row.get("verified"),
                        )
                    )
    olines.append("## 过期资产：超过 30 天未验证（%d）" % len(stale))
    olines.append("")
    olines.extend(["- " + s for s in stale] or ["- 无"])
    (views / "页面可达性分析报告.md").write_text(
        "\n".join(olines) + "\n", encoding="utf-8", newline="\n"
    )

    return {
        "module": module,
        "features": len(features),
        "pages": len(pages),
        "entries": len(entries),
        "flows": len(flows),
        "impacts": len(impacts),
        "orphans": len(result["orphan_pages"]),
        "hidden_only": len(result["hidden_only_pages"]),
    }


def render_root_index():
    base = asset_root()
    if not base.exists():
        base.mkdir(parents=True, exist_ok=True)
    lines = [
        "# testassets 测试资产图谱索引",
        "",
        "> 自动生成，勿手改：`python WebTools/common/graphlib.py render --all`。",
        "> YAML 为唯一事实来源；Mermaid/Markdown 是视图。业务规则查 `系统知识库/`，控件定位器查 `<库>/ui-map/`。",
        "",
        "| 模块 | 功能数 | 页面数 | 入口数 | 流程数 | 影响边数 | 不可达页面 | 视图 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for module in all_modules():
        data = _load_all(module)
        result, _r, _i = reachability(module)
        views = module_dir(module) / VIEWS_DIR
        lines.append(
            "| %s | %d | %d | %d | %d | %d | %d | [页面路由关系图](%s/%s/页面路由关系图.md) ｜ [菜单入口树](%s/%s/菜单入口树.md) ｜ [核心业务流程链路图](%s/%s/核心业务流程链路图.md) ｜ [功能影响分析图](%s/%s/功能影响分析图.md) ｜ [页面可达性分析报告](%s/%s/页面可达性分析报告.md) |"
            % (
                module,
                len(data["features"]),
                len(data["pages"]),
                len(data["entries"]),
                len(data["flows"]),
                len(data["impacts"]),
                len(result["orphan_pages"]),
                module,
                VIEWS_DIR,
                module,
                VIEWS_DIR,
                module,
                VIEWS_DIR,
                module,
                VIEWS_DIR,
                module,
                VIEWS_DIR,
            )
        )
    (base / INDEX_DOC).write_text(
        "\n".join(lines) + "\n", encoding="utf-8", newline="\n"
    )


def cmd_render(args):
    modules = all_modules() if getattr(args, "all", False) else target_modules(args)
    if not modules:
        print("（无 testassets 模块）")
        return 0
    for module in modules:
        stats = render_module(module)
        print(
            "已渲染 %s：功能 %d / 页面 %d / 入口 %d / 流程 %d / 影响 %d / 不可达页面 %d"
            % (
                module,
                stats["features"],
                stats["pages"],
                stats["entries"],
                stats["flows"],
                stats["impacts"],
                stats["orphans"],
            )
        )
    render_root_index()
    print("已刷新 %s" % (asset_root() / INDEX_DOC))
    return 0


# ------------------------- explore 对账 -------------------------


def _route_candidates(payload):
    urls = [payload.get("target_url"), payload.get("final_url")]
    for key in ("links", "nav_links"):
        for item in payload.get(key) or []:
            if isinstance(item, dict):
                urls.append(item.get("href") or "")
            elif isinstance(item, str):
                urls.append(item)
    out = {}
    for url in urls:
        if not url:
            continue
        text = str(url)
        if "#" in text:
            route = text.split("#", 1)[1]
        else:
            parsed = urlparse(text)
            route = parsed.path or ""
        route = route.split("?", 1)[0].strip()
        if not route.startswith("/") or len(route) < 2:
            continue
        out.setdefault(route, text)
    return out


def _route_matches(route, page):
    pattern = str(page.get("route_pattern") or page.get("route") or "")
    pattern = pattern.replace("/index.html#", "").split("?", 1)[0]
    if not pattern:
        return False
    if route == pattern:
        return True
    regex = (
        "^"
        + re.sub(
            r"\{[^/}]+\}",
            "[^/]+",
            re.escape(pattern).replace(r"\{", "{").replace(r"\}", "}"),
        )
        + "/?$"
    )
    try:
        return bool(re.match(regex, route))
    except re.error:
        return route.startswith(pattern)


def cmd_reconcile(args):
    module = _require_module(args)
    payload = json.loads(Path(args.explore).read_text(encoding="utf-8"))
    captured = str(payload.get("captured_at", ""))[:10] or _today()
    pages = load_table(module, "pages")
    entries = load_table(module, "entries")
    candidates = _route_candidates(payload)
    gaps = []
    for route, source in sorted(candidates.items()):
        if any(_route_matches(route, p) for p in pages if isinstance(p, dict)):
            continue
        gaps.append((route, source))
    print(
        "== reconcile %s（explore=%s，候选路由 %d，未登记缺口 %d）"
        % (module, args.explore, len(candidates), len(gaps))
    )
    for route, _source in gaps[:40]:
        print("  [缺口路由] %s" % route)
    nav = payload.get("nav_links") or []
    unmatched_menu = []
    for item in nav:
        if not isinstance(item, dict):
            continue
        href = str(item.get("href") or "")
        route = (
            href.split("#", 1)[1].split("?", 1)[0]
            if "#" in href
            else urlparse(href).path
        )
        if route and not any(
            _route_matches(route, p) for p in pages if isinstance(p, dict)
        ):
            unmatched_menu.append((item.get("text", ""), route))
    for text, route in unmatched_menu[:20]:
        print("  [未映射菜单] %s -> %s" % (text, route))
    result, _r, _i = reachability(module)
    for pid in result["orphan_pages"]:
        print("  [孤立页] %s" % pid)
    if args.write_draft and gaps:
        prefix = next(
            (
                str(p.get("page_id", "")).split(".")[0]
                for p in pages
                if isinstance(p, dict) and p.get("page_id")
            ),
            None,
        )
        if not prefix:
            try:
                kb.set_scope(args.scope)
                prefix = kb.current_scope().get("id", "mod")
            except SystemExit:
                prefix = "mod"
        known_routes = {
            str(p.get("route_pattern") or p.get("route"))
            for p in pages
            if isinstance(p, dict)
        }
        added = 0
        for route, _source in gaps:
            if route in known_routes:
                continue
            slug = re.sub(r"[^a-z0-9]+", "_", route.lower()).strip("_") or "index"
            pid = "%s.candidate.%s" % (prefix, slug[:40])
            if any(isinstance(p, dict) and p.get("page_id") == pid for p in pages):
                continue
            pages.append(
                {
                    "page_id": pid,
                    "title": "候选页面 %s" % route,
                    "route": "/index.html#%s" % route,
                    "route_pattern": route,
                    "env": [payload.get("env") or "uat"],
                    "area": "待归类",
                    "visibility": "unknown",
                    "state": "candidate",
                    "status": "candidate",
                    "verified": captured,
                    "evidence": ["explore:%s" % captured],
                }
            )
            added += 1
        if added:
            save_table(module, "pages", pages)
            render_module(module)
            render_root_index()
        print("已补录候选页面 %d 个（state=candidate，需人工确认后 verify）" % added)
    return 0


# ------------------------- 写入命令 -------------------------


def cmd_add_page(args):
    module = _require_module(args, write=True)
    pages = load_table(module, "pages")
    if any(isinstance(p, dict) and p.get("page_id") == args.page_id for p in pages):
        raise SystemExit("页面已存在：%s" % args.page_id)
    if not PAGE_ID_RE.match(args.page_id):
        raise SystemExit("page_id 非法：%s（需形如 contract.xxx）" % args.page_id)
    page = {
        "page_id": args.page_id,
        "title": args.title,
        "route": args.route,
        "route_pattern": args.route_pattern
        or (args.route.split("#", 1)[-1].split("?", 1)[0]),
        "env": [x.strip() for x in (args.env or "uat,sit").split(",") if x.strip()],
        "area": args.area or "其他",
        "visibility": args.visibility,
        "state": args.state,
        "status": "verified" if args.evidence else "candidate",
    }
    if args.kb_refs:
        page["kb_refs"] = [x.strip() for x in args.kb_refs.split(",") if x.strip()]
    if args.evidence:
        page["evidence"] = [x.strip() for x in args.evidence.split(",") if x.strip()]
        page["verified"] = args.verified or _today()
    pages.append(page)
    save_table(module, "pages", pages)
    render_module(module)
    render_root_index()
    print("已新增页面 %s（%s）" % (args.page_id, module))
    return 0


def cmd_add_feature(args):
    module = _require_module(args, write=True)
    features = load_table(module, "features")
    if any(
        isinstance(f, dict) and f.get("feature_id") == args.feature_id for f in features
    ):
        raise SystemExit("功能已存在：%s" % args.feature_id)
    if not FEATURE_ID_RE.match(args.feature_id):
        raise SystemExit("feature_id 非法（需 F_XXX）：%s" % args.feature_id)
    feat = {
        "feature_id": args.feature_id,
        "name": args.name,
        "purpose": args.purpose,
        "status": "verified" if args.evidence else "candidate",
        "entry_pages": [
            x.strip() for x in (args.entry_pages or "").split(",") if x.strip()
        ],
    }
    if args.kb_refs:
        feat["kb_refs"] = [x.strip() for x in args.kb_refs.split(",") if x.strip()]
    if args.cases:
        feat["cases"] = [x.strip() for x in args.cases.split(",") if x.strip()]
    if args.evidence:
        feat["evidence"] = [x.strip() for x in args.evidence.split(",") if x.strip()]
        feat["verified"] = args.verified or _today()
    features.append(feat)
    save_table(module, "features", features)
    render_module(module)
    render_root_index()
    print("已新增功能 %s（%s）" % (args.feature_id, module))
    return 0


def cmd_add_entry(args):
    module = _require_module(args, write=True)
    entries = load_table(module, "entries")
    if args.kind == "hidden" and not args.condition:
        raise SystemExit("hidden 入口必须提供 --condition")
    item = {"from": args.from_ref, "to": args.to_ref, "kind": args.kind}
    if args.condition:
        item["condition"] = args.condition
    if args.role:
        item["role"] = args.role
    item["status"] = "verified" if args.evidence else "candidate"
    if args.evidence:
        item["evidence"] = [x.strip() for x in args.evidence.split(",") if x.strip()]
        item["verified"] = args.verified or _today()
    entries.append(item)
    save_table(module, "entries", entries)
    render_module(module)
    render_root_index()
    print("已新增入口 %s -> %s（%s）" % (args.from_ref, args.to_ref, module))
    return 0


def cmd_add_flow(args):
    module = _require_module(args, write=True)
    flows = load_table(module, "flows")
    if not FLOW_ID_RE.match(args.flow_id):
        raise SystemExit("flow_id 非法（需 FLOW_XXX）：%s" % args.flow_id)
    item = {
        "flow_id": args.flow_id,
        "name": args.name,
        "stages": [x.strip() for x in args.stages.split(">") if x.strip()],
        "status": "verified" if args.evidence else "candidate",
    }
    if args.feature_id:
        item["feature_id"] = args.feature_id
    if args.entry_pages:
        item["entry_pages"] = [
            x.strip() for x in args.entry_pages.split(",") if x.strip()
        ]
    if args.stage_refs:
        item["stage_refs"] = args.stage_refs
    if args.evidence:
        item["evidence"] = [x.strip() for x in args.evidence.split(",") if x.strip()]
        item["verified"] = args.verified or _today()
    flows.append(item)
    save_table(module, "flows", flows)
    render_module(module)
    render_root_index()
    print("已新增流程 %s（%s）" % (args.flow_id, module))
    return 0


def cmd_add_impact(args):
    module = _require_module(args, write=True)
    impacts = load_table(module, "impacts")
    item = {
        "from": args.from_feature,
        "to": args.to_feature,
        "type": args.type,
        "status": args.status,
        "basis": args.basis,
    }
    if args.evidence:
        item["evidence"] = [x.strip() for x in args.evidence.split(",") if x.strip()]
        item["verified"] = args.verified or _today()
    impacts.append(item)
    save_table(module, "impacts", impacts)
    render_module(module)
    render_root_index()
    print("已新增影响边 %s -> %s（%s）" % (args.from_feature, args.to_feature, module))
    return 0


def cmd_verify(args):
    module = _require_module(args)
    today = args.date or _today()
    if not _parse_date(today):
        raise SystemExit("--date 非 YYYY-MM-DD")
    evidence = [x.strip() for x in (args.evidence or "").split(",") if x.strip()]
    if not evidence:
        raise SystemExit("verify 必须提供 --evidence（explore/CASE/KB/实测证据）")
    changed = False
    for kind, id_field in (
        ("pages", "page_id"),
        ("features", "feature_id"),
        ("flows", "flow_id"),
    ):
        rows = load_table(module, kind)
        for row in rows:
            if isinstance(row, dict) and row.get(id_field) == args.ident:
                row["status"] = args.status or "verified"
                row["verified"] = today
                row["evidence"] = evidence
                changed = True
        if changed:
            save_table(module, kind, rows)
            break
    if not changed:
        # 入口边按 to/from 匹配
        entries = load_table(module, "entries")
        for ent in entries:
            if isinstance(ent, dict) and args.ident in (ent.get("to"), ent.get("from")):
                ent["status"] = args.status or "verified"
                ent["verified"] = today
                ent["evidence"] = evidence
                changed = True
    if not changed:
        raise SystemExit("找不到节点：%s" % args.ident)
    render_module(module)
    render_root_index()
    print(
        "已核对更新 %s（%s）-> %s @ %s"
        % (args.ident, module, args.status or "verified", today)
    )
    return 0


# ------------------------- 校验入口 -------------------------


def cmd_init(args):
    if getattr(args, "all", False):
        modules = [r.get("dir") or r.get("id") for r in kb.load_registry()]
        for module in modules:
            directory, created = ensure_module(module)
            print("已初始化 %s（新建文件 %d）" % (directory, len(created)))
        ensure_shared()
        render_root_index()
    else:
        module = _require_module(args, write=True)
        directory, created = ensure_module(module)
        print("已初始化 %s（新建文件 %d）" % (directory, len(created)))
    return 0


def cmd_validate(args):
    modules = target_modules(args)
    if not modules and not getattr(args, "all", False):
        print("（无 testassets 模块，可先 graphlib.py init --all）")
        return 0
    any_bad = False
    for module in modules:
        errors, warnings, stats = validate_module(module, days=args.days)
        print(
            "== %s（功能 %d / 页面 %d / 入口 %d / 流程 %d / 影响 %d）"
            % (
                module,
                stats["features"],
                stats["pages"],
                stats["entries"],
                stats["flows"],
                stats["impacts"],
            )
        )
        for e in errors:
            print("  [错误] %s" % e)
        for w in warnings:
            print("  [提示] %s" % w)
        if errors:
            any_bad = True
            print("  结论：未通过（%d 个错误）" % len(errors))
        else:
            print("  结论：通过")
    return 1 if (any_bad and args.strict) else 0


def cmd_stats(args):
    for module in target_modules(args):
        errors, warnings, stats = validate_module(module, days=args.days)
        result, _r, _i = reachability(module)
        print(
            "%-8s 功能 %3d ｜ 页面 %3d ｜ 入口 %3d ｜ 流程 %2d ｜ 影响 %2d ｜ 孤立 %2d ｜ 仅隐藏 %2d ｜ 问题 %d"
            % (
                module,
                stats["features"],
                stats["pages"],
                stats["entries"],
                stats["flows"],
                stats["impacts"],
                len(result["orphan_pages"]),
                len(result["hidden_only_pages"]),
                len(errors),
            )
        )
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="testassets 测试资产图谱工具（功能/页面/入口/流程/影响）"
    )
    sub = parser.add_subparsers(dest="cmd", required=True)

    def add_scope(p, all_flag=True):
        p.add_argument(
            "--scope",
            default=None,
            help="知识库 scope（默认配置默认库），映射到同名模块目录",
        )
        p.add_argument(
            "--module", default=None, help="直接指定 testassets 下模块目录名（如 合同）"
        )
        if all_flag:
            p.add_argument("--all", action="store_true", help="遍历全部模块")

    p = sub.add_parser("init", help="创建/修复模块图谱骨架（可重复执行）")
    p.add_argument("--scope", default=None)
    p.add_argument("--module", default=None)
    p.add_argument("--all", action="store_true")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("validate", help="校验图谱结构/引用/证据/过期/ui-map 一致性")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--strict", action="store_true")
    add_scope(p)
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("list", help="列出功能与页面")
    add_scope(p)
    p.set_defaults(func=cmd_list)

    p = sub.add_parser("find", help="按意图检索功能/页面/入口/流程")
    p.add_argument("--query", required=True)
    p.add_argument("--limit", type=int, default=10)
    add_scope(p)
    p.set_defaults(func=cmd_find)

    p = sub.add_parser("get", help="查看节点详情与关联边")
    p.add_argument("ident")
    add_scope(p)
    p.set_defaults(func=cmd_get)

    p = sub.add_parser("related", help="按功能/页面查关联功能、页面、流程、用例")
    p.add_argument("--feature", default=None)
    p.add_argument("--page", default=None)
    add_scope(p)
    p.set_defaults(func=cmd_related)

    p = sub.add_parser("orphans", help="可达性与孤立页报告")
    add_scope(p)
    p.set_defaults(func=cmd_orphans)

    p = sub.add_parser("stats", help="模块覆盖统计")
    p.add_argument("--days", type=int, default=30)
    add_scope(p)
    p.set_defaults(func=cmd_stats)

    p = sub.add_parser("render", help="生成 Mermaid/Markdown 视图与根索引（自动）")
    add_scope(p)
    p.set_defaults(func=cmd_render)

    p = sub.add_parser(
        "reconcile", help="用 explore 导出对账补缺口（路由/菜单/孤立页）"
    )
    p.add_argument("--explore", required=True)
    p.add_argument(
        "--write-draft", action="store_true", help="把缺口路由补为 candidate 页面"
    )
    add_scope(p)
    p.set_defaults(func=cmd_reconcile)

    p = sub.add_parser("add-page", help="新增页面节点")
    p.add_argument("--page-id", required=True, dest="page_id")
    p.add_argument("--title", required=True)
    p.add_argument("--route", required=True)
    p.add_argument("--route-pattern", default="")
    p.add_argument("--area", default="")
    p.add_argument("--env", default="uat,sit")
    p.add_argument("--visibility", default="normal", choices=VISIBILITIES)
    p.add_argument("--state", default="active", choices=PAGE_STATES)
    p.add_argument("--kb-refs", default="")
    p.add_argument("--evidence", default="")
    p.add_argument("--verified", default=None)
    add_scope(p)
    p.set_defaults(func=cmd_add_page)

    p = sub.add_parser("add-feature", help="新增功能节点")
    p.add_argument("--feature-id", required=True, dest="feature_id")
    p.add_argument("--name", required=True)
    p.add_argument("--purpose", required=True)
    p.add_argument("--entry-pages", default="")
    p.add_argument("--kb-refs", default="")
    p.add_argument("--cases", default="")
    p.add_argument("--evidence", default="")
    p.add_argument("--verified", default=None)
    add_scope(p)
    p.set_defaults(func=cmd_add_feature)

    p = sub.add_parser("add-entry", help="新增入口边（隐藏入口必须写 condition）")
    p.add_argument("--from", required=True, dest="from_ref")
    p.add_argument("--to", required=True, dest="to_ref")
    p.add_argument("--kind", required=True, choices=ENTRY_KINDS)
    p.add_argument("--condition", default="")
    p.add_argument("--role", default="")
    p.add_argument("--evidence", default="")
    p.add_argument("--verified", default=None)
    add_scope(p)
    p.set_defaults(func=cmd_add_entry)

    p = sub.add_parser("add-flow", help="新增核心业务流程链路（阶段用 > 分隔）")
    p.add_argument("--flow-id", required=True, dest="flow_id")
    p.add_argument("--name", required=True)
    p.add_argument("--stages", required=True)
    p.add_argument("--feature-id", default="")
    p.add_argument("--entry-pages", default="")
    p.add_argument("--stage-refs", default="")
    p.add_argument("--evidence", default="")
    p.add_argument("--verified", default=None)
    add_scope(p)
    p.set_defaults(func=cmd_add_flow)

    p = sub.add_parser("add-impact", help="新增功能影响边")
    p.add_argument("--from", required=True, dest="from_feature")
    p.add_argument("--to", required=True, dest="to_feature")
    p.add_argument("--type", required=True, choices=IMPACT_TYPES)
    p.add_argument("--basis", required=True)
    p.add_argument("--status", default="hypothesis", choices=NODE_STATUSES)
    p.add_argument("--evidence", default="")
    p.add_argument("--verified", default=None)
    add_scope(p)
    p.set_defaults(func=cmd_add_impact)

    p = sub.add_parser("verify", help="核对后更新节点/入口的验证状态与证据")
    p.add_argument("ident")
    p.add_argument("--evidence", required=True)
    p.add_argument("--date", default=None)
    p.add_argument("--status", default="verified", choices=NODE_STATUSES)
    add_scope(p)
    p.set_defaults(func=cmd_verify)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
