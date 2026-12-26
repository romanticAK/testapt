# -*- coding: utf-8 -*-
"""场景脚本库工具：场景清单检索、复用执行、模块脚手架与一致性校验。

场景脚本库结构：
    场景脚本库/
      00-模块索引.md
      _模板/场景用例.md
      <模块>/场景用例.md
      <模块>/<NN-分类>/<脚本>.py

常用命令：
    python WebTools/common/caselib.py list [--module 合同] [--status 可用]
    python WebTools/common/caselib.py match --query "提交国内电子合同"
    python WebTools/common/caselib.py show CASE-CON-SUB-001
    python WebTools/common/caselib.py run CASE-CON-SUB-001 --env uat --dry-run
    python WebTools/common/caselib.py new-module --name "用印" --scope seal
    python WebTools/common/caselib.py new-category --module 合同 --name "签署盖章"
    python WebTools/common/caselib.py add-case --module 合同 --name "..." --script ...
    python WebTools/common/caselib.py update CASE-CON-SUB-001 --name "..." --checkpoints "..."
    python WebTools/common/caselib.py run-suite --module 合同 --status 待验证
    python WebTools/common/caselib.py sync-index
    python WebTools/common/caselib.py sync-manifest --all
    python WebTools/common/caselib.py validate
    python WebTools/common/caselib.py stats

分类约定：
    用户未指定分类时，场景由 testapt 自行命名，统一归入 `未归档场景`
    （目录 <模块>/99-未归档场景/，ID 缩写 UNC）；用户指定分类时按用户的分类建目录与分节。
"""

import argparse
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

try:
    from .config import default_env_name, get_path, load_config, project_root
except ImportError:  # 允许 python WebTools/common/caselib.py 直接运行
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from common.config import default_env_name, get_path, load_config, project_root

MANIFEST_NAME = "场景用例.md"
INDEX_NAME = "00-模块索引.md"
TEMPLATE_REL = Path("_模板") / MANIFEST_NAME
SKIP_DIRS = {"_模板", "__pycache__"}

COLUMNS = [
    "用例ID",
    "场景分类",
    "场景名",
    "触发关键词",
    "脚本路径",
    "检查点",
    "默认环境",
    "前置/参数",
    "状态",
    "最近验证",
]
INDEX_COLUMNS = [
    "模块",
    "scope",
    "类型",
    "用例目录",
    "清单",
    "状态",
    "用例数",
    "最近更新",
]
STATUSES = ("可用", "待验证", "已废弃", "重复")
ACTIVE_STATUSES = ("可用", "待验证")
ID_PREFIX = {"contract": "CON", "case": "CASE"}
UNFILED_CATEGORY = "未归档场景"
UNFILED_DIR = "99-未归档场景"
UNFILED_ABBR = "UNC"
CATEGORY_DIR_RE = re.compile(r"^(\d{2,})-(.+)$")
SECTION_RE = re.compile(r"^###\s*(.+?)（(\d+)）\s*$")
CASE_ID_RE = re.compile(r"^CASE-([A-Z0-9]+)-([A-Z0-9]+)-(\d{3})$")

RESULT_RE = re.compile(r"^\s*RESULT\s*[:：]\s*(PASS|FAIL|BLOCKED)\b", re.I)
CHECKPOINT_RE = re.compile(
    r"^\s*CHECKPOINT\s*[:：]\s*(?P<name>[^|｜]+?)\s*[|｜]\s*"
    r"(?P<status>PASS|FAIL|SKIP)\b\s*(?:[|｜]\s*(?P<detail>.*))?$",
    re.I,
)


def root():
    return project_root()


def case_root():
    try:
        return get_path("case_lib", "场景脚本库")
    except KeyError:
        return root() / "场景脚本库"


def knowledge_scopes():
    cfg = load_config()
    return list((cfg.get("knowledge") or {}).get("scopes") or [])


def id_prefix(scope_id, module):
    if scope_id in ID_PREFIX:
        return ID_PREFIX[scope_id]
    cleaned = re.sub(r"[^0-9A-Za-z]", "", str(scope_id or "")).upper()
    return cleaned[:6] or re.sub(r"[^0-9A-Za-z]", "", str(module)).upper()[:6] or "MOD"


def module_dir(module):
    return case_root() / module


def manifest_path(module):
    return module_dir(module) / MANIFEST_NAME


def read_text(path):
    return Path(path).read_text(encoding="utf-8-sig")


def write_text(path, text):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(text, encoding="utf-8")


def parse_tables(path, required=None, skip_overview=False):
    """解析文件中全部包含 required 列的 Markdown 表格。

    返回 blocks 列表，每块为 dict：
      columns / rows（每行 dict，另带 `_line` 为 0-based 行号）/ start / end
    start/end 为表格头行与其后数据区的行号区间（end 为表格后第一行）。
    skip_overview=True 时忽略 `<!-- case-lib:overview:start/end -->` 之间的表格
    （场景总览里的导航表也含“用例ID”列，不能当作用例行）。
    """
    lines = read_text(path).splitlines()
    hidden = set()
    if skip_overview:
        inside = False
        for n, line in enumerate(lines):
            stripped = line.strip()
            if stripped == OVERVIEW_START:
                inside = True
                hidden.add(n)
                continue
            if stripped == OVERVIEW_END:
                inside = False
                hidden.add(n)
                continue
            if inside:
                hidden.add(n)
    blocks = []
    i = 0
    while i < len(lines):
        line = lines[i]
        if not line.strip().startswith("|") or i in hidden:
            i += 1
            continue
        columns = _split_row(line)
        if not columns or (required and required not in columns):
            i += 1
            continue
        rows = []
        j = i + 1
        while j < len(lines) and lines[j].strip().startswith("|"):
            values = _split_row(lines[j])
            if not _is_separator(values):
                if len(values) < len(columns):
                    values += [""] * (len(columns) - len(values))
                row = dict(zip(columns, values[: len(columns)]))
                row["_line"] = j
                rows.append(row)
            j += 1
        blocks.append({"columns": columns, "rows": rows, "start": i, "end": j})
        i = j
    return blocks


def parse_table(path, required=None):
    """解析第一个包含 required 列的 Markdown 表格。返回 (columns, rows, lines, start, end)。"""
    lines = read_text(path).splitlines()
    blocks = parse_tables(path, required=required)
    if not blocks:
        return [], [], lines, -1, -1
    b = blocks[0]
    return b["columns"], b["rows"], lines, b["start"], b["end"]


def manifest_rows(path):
    """清单全部表格的数据行（跨分类小节合并），值已去掉 markdown 装饰。"""
    rows = []
    for block in parse_tables(path, required="用例ID", skip_overview=True):
        for row in block["rows"]:
            item = {k: strip_md(v) for k, v in row.items() if k != "_line"}
            if item.get("用例ID"):
                item["_line"] = row["_line"]
                rows.append(item)
    return rows


def _split_row(line):
    text = line.strip()
    if text.startswith("|"):
        text = text[1:]
    if text.endswith("|"):
        text = text[:-1]
    return [c.strip() for c in text.split("|")]


def _is_separator(cells):
    return bool(cells) and all(re.fullmatch(r":?-{2,}:?", c.strip()) for c in cells)


def strip_md(value):
    text = str(value or "").strip()
    if text.startswith("`") and text.endswith("`") and len(text) > 1:
        text = text[1:-1]
    text = text.replace("\\|", "|")
    return text.strip()


def module_names():
    root_dir = case_root()
    if not root_dir.exists():
        return []
    names = []
    for p in sorted(root_dir.iterdir()):
        if not p.is_dir() or p.name in SKIP_DIRS or p.name.startswith("."):
            continue
        names.append(p.name)
    return names


def load_cases(include_inactive=True):
    cases = []
    for module in module_names():
        manifest = manifest_path(module)
        if not manifest.exists():
            continue
        for item in manifest_rows(manifest):
            item["模块"] = module
            item["清单路径"] = str(manifest.relative_to(root())).replace("\\", "/")
            if not include_inactive and item.get("状态") not in ACTIVE_STATUSES:
                continue
            cases.append(item)
    return cases


def find_case(case_id):
    target = case_id.strip().upper()
    for item in load_cases(include_inactive=True):
        if item.get("用例ID", "").upper() == target:
            return item
    return None


def _normalize(text):
    return re.sub(r"[\s\-_/、，。；;:：|（）()\[\]【】.]+", "", str(text or "")).lower()


def _bigrams(text):
    return {text[i : i + 2] for i in range(len(text) - 1)} if len(text) > 1 else {text}


def _score(query, item):
    q = _normalize(query)
    if not q:
        return 0
    name = _normalize(item.get("场景名"))
    keywords = [k for k in re.split(r"[/、,，;；\s]+", item.get("触发关键词", "")) if k]
    hay = _normalize(
        name + "".join(keywords) + item.get("场景分类", "") + item.get("用例ID", "")
    )
    score = 0
    if q in name or (name and name in q):
        score += 60
    qa, ha = _bigrams(q), _bigrams(hay)
    if qa and ha:
        score += int(50 * (2 * len(qa & ha) / (len(qa) + len(ha))))
    for kw in keywords:
        nk = _normalize(kw)
        if nk and (nk in q or q in nk):
            score += 20
    return score


def _row_line(values):
    return "| " + " | ".join(str(v).replace("|", "\\|") for v in values) + " |"


def _load_index():
    path = case_root() / INDEX_NAME
    if not path.exists():
        return [], []
    _, rows, _, _, _ = parse_table(path, required="模块")
    return rows, [strip_md(r.get("模块", "")) for r in rows]


def _save_index(rows):
    path = case_root() / INDEX_NAME
    header = read_text(path).splitlines()
    table_idx = next(
        (
            i
            for i, line in enumerate(header)
            if line.strip().startswith("|") and "模块" in line
        ),
        None,
    )
    if table_idx is None:
        raise RuntimeError("00-模块索引.md 中未找到模块表格")
    end = table_idx + 2
    while end < len(header) and header[end].strip().startswith("|"):
        end += 1
    new_lines = header[: table_idx + 2]
    for row in rows:
        new_lines.append(_row_line([row.get(c, "") for c in INDEX_COLUMNS]))
    new_lines.extend(header[end:])
    write_text(path, "\n".join(new_lines) + "\n")


def register_module(
    module, scope_id="", scope_type="module", status="维护中", count=0, last=None
):
    rows, _ = _load_index()
    last = last or datetime.now().strftime("%Y-%m-%d")
    record = {
        "模块": module,
        "scope": scope_id or "-",
        "类型": scope_type,
        "用例目录": "`场景脚本库/%s/`" % module,
        "清单": "[%s](%s/%s)" % (MANIFEST_NAME, module, MANIFEST_NAME),
        "状态": status,
        "用例数": str(count),
        "最近更新": last,
    }
    for i, row in enumerate(rows):
        if strip_md(row.get("模块")) == module:
            rows[i] = record
            break
    else:
        rows.append(record)
    _save_index(rows)
    return record


def module_manifest_rows(module):
    manifest = manifest_path(module)
    if not manifest.exists():
        return []
    return manifest_rows(manifest)


OVERVIEW_START = "<!-- case-lib:overview:start -->"
OVERVIEW_END = "<!-- case-lib:overview:end -->"
OVERVIEW_HEADING = "## 场景总览"
SECTION_HEADING = "## 场景用例"
DETAIL_HEADING = "## 用例详情"


def anchor_of(category):
    text = re.sub(r"\s+", "-", str(category or "").strip())
    text = re.sub(r"[（）()【】\[\]|/\\#]+", "", text)
    return "cat-%s" % (text or "未分类")


def _raw_manifest_rows(manifest):
    """按文件出现顺序返回原始单元格（保留 `反引号` 与转义）。"""
    out = []
    for block in parse_tables(manifest, required="用例ID", skip_overview=True):
        for row in block["rows"]:
            cells = {c: row.get(c, "") for c in COLUMNS}
            if not strip_md(cells.get("用例ID")):
                continue
            out.append(cells)
    return out


def _group_rows(rows):
    groups = []
    index = {}
    for row in rows:
        cat = strip_md(row.get("场景分类")) or "未分类"
        if cat not in index:
            index[cat] = []
            groups.append((cat, index[cat]))
        index[cat].append(row)
    return groups


def _range_of(rows):
    ids = [strip_md(r.get("用例ID")) for r in rows if strip_md(r.get("用例ID"))]
    if not ids:
        return "-"
    return ids[0] if len(ids) == 1 else "%s ~ %s" % (ids[0], ids[-1])


def render_overview(rows):
    total = len(rows)
    counts = {}
    for row in rows:
        status = strip_md(row.get("状态")) or "未知"
        counts[status] = counts.get(status, 0) + 1
    groups = _group_rows(rows)
    lines = [
        OVERVIEW_START,
        "> 本节由 `python WebTools/common/caselib.py sync-manifest` 生成，勿手改。",
        "",
        "| 指标 | 数量 |",
        "|---|---|",
        "| 场景用例总数 | %d |" % total,
    ]
    for status in STATUSES:
        if status in counts:
            lines.append("| %s | %d |" % (status, counts[status]))
    for status, num in counts.items():
        if status not in STATUSES:
            lines.append("| %s | %d |" % (status, num))
    lines += [
        "| 场景分类数 | %d |" % len(groups),
        "",
        "**分类导航**",
        "",
        "| 场景分类 | 条数 | 用例ID |",
        "|---|---|---|",
    ]
    for cat, items in groups:
        lines.append(
            "| [%s](#%s) | %d | %s |"
            % (cat, anchor_of(cat), len(items), _range_of(items))
        )
    lines.append(OVERVIEW_END)
    return lines


def render_manifest(module):
    manifest = manifest_path(module)
    lines = read_text(manifest).splitlines()
    rows = _raw_manifest_rows(manifest)
    deduped = []
    seen_ids = set()
    dropped = 0
    for row in rows:
        cid = strip_md(row.get("用例ID"))
        if cid in seen_ids:
            dropped += 1
            continue
        seen_ids.add(cid)
        deduped.append(row)
    if dropped:
        print("[warn] %s 存在重复用例行 %d 条，已按首次出现保留" % (manifest, dropped))
    rows = deduped

    detail = []
    for i, line in enumerate(lines):
        if line.strip() == DETAIL_HEADING:
            detail = lines[i:]
            break

    stops = {OVERVIEW_HEADING, SECTION_HEADING, DETAIL_HEADING}
    head_lines = []
    for line in lines:
        stripped = line.strip()
        if stripped in stops or stripped.startswith("## ") or stripped.startswith("|"):
            break
        head_lines.append(line)
    head = "\n".join(head_lines).rstrip()

    out = [head, "", OVERVIEW_HEADING, ""]
    out += render_overview(rows)
    out += ["", SECTION_HEADING]
    for cat, items in _group_rows(rows):
        out += [
            "",
            '<a id="%s"></a>' % anchor_of(cat),
            "### %s（%d）" % (cat, len(items)),
            "",
        ]
        out.append("| " + " | ".join(COLUMNS) + " |")
        out.append("|" + "---|" * len(COLUMNS))
        for row in items:
            cells = [(row.get(c, "") or "").strip() for c in COLUMNS]
            out.append("| " + " | ".join(cells) + " |")
    if detail:
        out += ["", "\n".join(detail).rstrip()]
    return "\n".join(out).rstrip() + "\n"


def sync_manifest(modules=None, check=False):
    targets = modules or module_names()
    stale = []
    for module in targets:
        manifest = manifest_path(module)
        if not manifest.exists():
            print("[skip] 清单不存在：%s" % manifest)
            continue
        new = render_manifest(module)
        if new == read_text(manifest):
            continue
        stale.append(module)
        if check:
            continue
        write_text(manifest, new)
        print("已刷新清单：%s" % manifest)
    if check:
        if stale:
            print(
                "清单统计/分节已过期：%s（运行 sync-manifest 修复）" % "、".join(stale)
            )
            return 1
        print("清单统计/分节均为最新")
        return 0
    if not stale:
        print("清单已是最新，无需刷新")
    return 0


def category_dirs(module):
    """返回 {分类名: 目录名}，来自 <模块>/NN-分类/ 实际目录。"""
    out = {}
    base = module_dir(module)
    if not base.exists():
        return out
    for p in sorted(base.iterdir()):
        if not p.is_dir():
            continue
        m = CATEGORY_DIR_RE.match(p.name)
        if m:
            out[m.group(2)] = p.name
    return out


def ensure_category_dir(module, category, directory=None):
    """确保分类目录存在，返回 (目录名, 是否新建)。

    未归档场景固定 99-未归档场景；其他分类按 01/02/... 顺延。
    """
    category = (category or "").strip() or UNFILED_CATEGORY
    existing = category_dirs(module)
    if directory:
        name = directory.strip()
        target = module_dir(module) / name
        created = not target.exists()
        target.mkdir(parents=True, exist_ok=True)
        return name, created
    if category in existing:
        return existing[category], False
    if category == UNFILED_CATEGORY:
        name = UNFILED_DIR
    else:
        nums = []
        for dirname in existing.values():
            m = CATEGORY_DIR_RE.match(dirname)
            if m:
                nums.append(int(m.group(1)))
        name = "%02d-%s" % ((max(nums) + 1) if nums else 1, category)
    target = module_dir(module) / name
    created = not target.exists()
    target.mkdir(parents=True, exist_ok=True)
    return name, created


def category_abbr(module, category, explicit=None):
    """分类对应的 ID 缩写：显式 > 清单既有 ID 反推 > 未归档固定 UNC。"""
    if explicit:
        abbr = explicit.strip().upper()
        if not re.fullmatch(r"[A-Z0-9]{2,6}", abbr):
            raise SystemExit("分类缩写非法（2-6 位大写字母/数字）：%s" % explicit)
        return abbr
    category = (category or "").strip() or UNFILED_CATEGORY
    if category == UNFILED_CATEGORY:
        return UNFILED_ABBR
    for item in module_manifest_rows(module):
        m = CASE_ID_RE.match(strip_md(item.get("用例ID")))
        if m and strip_md(item.get("场景分类")) == category:
            return m.group(2)
    return None


def next_case_id(module, abbr):
    """按 <前缀>-<缩写>-<序号> 生成下一个未被占用的用例 ID。"""
    prefix = None
    seqs = []
    for item in module_manifest_rows(module):
        m = CASE_ID_RE.match(strip_md(item.get("用例ID")))
        if not m:
            continue
        prefix = prefix or m.group(1)
        if m.group(2) == abbr:
            seqs.append(int(m.group(3)))
    if not prefix:
        prefix = re.sub(r"[^0-9A-Za-z]", "", str(module)).upper()[:6] or "MOD"
    return "CASE-%s-%s-%03d" % (prefix, abbr, (max(seqs) + 1) if seqs else 1)


def _find_section(lines, category):
    for i, line in enumerate(lines):
        m = SECTION_RE.match(line.strip())
        if m and m.group(1).strip() == category:
            return i
    return None


def _section_table_bounds(lines, heading_idx):
    start = None
    i = heading_idx + 1
    while i < len(lines):
        s = lines[i].strip()
        if s.startswith("### ") or s.startswith("## "):
            break
        if s.startswith("|"):
            if start is None:
                start = i
            i += 1
            continue
        if start is not None:
            break
        i += 1
    if start is None:
        return None
    end = start
    while end < len(lines) and lines[end].strip().startswith("|"):
        end += 1
    return start, end


def _table_block(category, values):
    return [
        "",
        '<a id="%s"></a>' % anchor_of(category),
        "### %s（1）" % category,
        "",
        "| " + " | ".join(COLUMNS) + " |",
        "|" + "---|" * len(COLUMNS),
        _row_line([values.get(c, "") for c in COLUMNS]),
        "",
    ]


def insert_case_row(module, values):
    """把一行用例写入对应分类小节（小节/表格缺失则新建），不刷新总览。"""
    manifest = manifest_path(module)
    lines = read_text(manifest).splitlines()
    category = strip_md(values.get("场景分类")) or UNFILED_CATEGORY
    values["场景分类"] = category
    heading = _find_section(lines, category)
    if heading is not None:
        bounds = _section_table_bounds(lines, heading)
        if bounds:
            lines.insert(bounds[1], _row_line([values.get(c, "") for c in COLUMNS]))
            write_text(manifest, "\n".join(lines).rstrip("\n") + "\n")
            return
        block = _table_block(category, values)[3:]
        lines[heading + 1 : heading + 1] = block
        write_text(manifest, "\n".join(lines).rstrip("\n") + "\n")
        return
    detail = next((i for i, l in enumerate(lines) if l.strip() == DETAIL_HEADING), None)
    block = _table_block(category, values)
    if detail is not None:
        lines[detail:detail] = block
    else:
        lines.extend(block)
    write_text(manifest, "\n".join(lines).rstrip("\n") + "\n")


def _case_row_cells(module, case_id):
    manifest = manifest_path(module)
    lines = read_text(manifest).splitlines()
    for block in parse_tables(manifest, required="用例ID", skip_overview=True):
        for row in block["rows"]:
            if strip_md(row.get("用例ID")) == case_id:
                cells = _split_row(lines[row["_line"]])
                if len(cells) < len(COLUMNS):
                    cells += [""] * (len(COLUMNS) - len(cells))
                return lines, row["_line"], dict(zip(COLUMNS, cells[: len(COLUMNS)]))
    return lines, None, None


def _norm_cell(key, value):
    text = str(value if value is not None else "").strip()
    if key == "脚本路径" and text and not text.startswith("`"):
        return "`%s`" % text
    return text


def new_category(module, name, directory=None, dry_run=False):
    if not module_dir(module).exists():
        print("模块目录不存在：%s" % module_dir(module))
        return 1
    name = (name or "").strip()
    if not name or any(sep in name for sep in ("/", "\\")):
        print("分类名非法：%s" % name)
        return 1
    dirname, created = (
        ensure_category_dir(module, name, directory)
        if not dry_run
        else (
            directory
            or (UNFILED_DIR if name == UNFILED_CATEGORY else "<自动编号>-%s" % name),
            True,
        )
    )
    print(
        "%s分类目录：%s（%s）"
        % ("将创建" if dry_run else ("已创建" if created else "已存在"), dirname, name)
    )
    return 0


def add_case(
    module,
    name,
    script,
    category=None,
    abbr=None,
    keywords="",
    checkpoints="",
    env=None,
    status="待验证",
    precondition="按脚本内参数",
    dry_run=False,
):
    if not module_dir(module).exists():
        print("模块目录不存在：%s（先 caselib.py new-module）" % module_dir(module))
        return 1
    if not manifest_path(module).exists():
        print("模块缺少清单：%s" % manifest_path(module))
        return 1
    category = (category or "").strip() or UNFILED_CATEGORY
    script_path = Path(str(script).replace("\\", "/"))
    spath = script_path if script_path.is_absolute() else root() / script_path
    rel_script = (
        str(spath.relative_to(root())).replace("\\", "/") if spath.exists() else ""
    )
    if not spath.exists():
        print("脚本不存在：%s（add-case 不代写脚本，请先落盘）" % spath)
        return 1
    if spath.suffix.lower() != ".py":
        print("脚本不是 .py：%s" % spath)
        return 1
    if status not in STATUSES:
        print("状态非法：%s（可选：%s）" % (status, " / ".join(STATUSES)))
        return 1
    resolved = category_abbr(module, category, abbr)
    if not resolved:
        print(
            "分类「%s」缺少 ID 缩写，请用 --abbr 指定（2-6 位大写字母/数字）" % category
        )
        return 1
    case_id = next_case_id(module, resolved)
    values = {
        "用例ID": case_id,
        "场景分类": category,
        "场景名": name,
        "触发关键词": keywords or name,
        "脚本路径": rel_script,
        "检查点": checkpoints,
        "默认环境": env or default_env_name() or "uat",
        "前置/参数": precondition,
        "状态": status,
        "最近验证": "",
    }
    if dry_run:
        print("[dry-run] 模块：%s｜分类：%s｜用例ID：%s" % (module, category, case_id))
        for key in COLUMNS:
            print("  %s：%s" % (key, values[key]))
        print("  分类目录：%s" % ensure_category_dir(module, category)[0])
        return 0
    dirname, created = ensure_category_dir(module, category)
    insert_case_row(module, values)
    sync_manifest([module])
    print("已登记用例：%s（%s/%s）" % (case_id, module, category))
    print("分类目录：%s%s" % (dirname, "（新建）" if created else ""))
    print("脚本：%s" % rel_script)
    return 0


def update_case(case_id, changes, dry_run=False):
    case = find_case(case_id)
    if not case:
        print("未找到用例：%s" % case_id)
        return 1
    module = case["模块"]
    lines, lineno, cells = _case_row_cells(module, case["用例ID"])
    if lineno is None:
        print("清单中未定位到用例行：%s" % case["用例ID"])
        return 1
    pending = {k: v for k, v in changes.items() if v is not None}
    if not pending:
        print(
            "未指定要修改的字段（--name/--keywords/--checkpoints/--status/--env/--condition/--category/--script）"
        )
        return 1
    if "状态" in pending and pending["状态"] not in STATUSES:
        print("状态非法：%s（可选：%s）" % (pending["状态"], " / ".join(STATUSES)))
        return 1
    if "默认环境" in pending and pending["默认环境"] not in ("", "sit", "uat"):
        print("默认环境非法：%s（可选：sit / uat）" % pending["默认环境"])
        return 1
    if "脚本路径" in pending:
        spath = root() / pending["脚本路径"].strip()
        if not spath.exists():
            print("脚本不存在：%s" % spath)
            return 1
    if "场景分类" in pending:
        pending["场景分类"] = pending["场景分类"].strip() or UNFILED_CATEGORY

    diff = []
    for key, value in pending.items():
        new = _norm_cell(key, value)
        old = _norm_cell(key, cells.get(key))
        if strip_md(new) != strip_md(old):
            diff.append((key, strip_md(old), strip_md(new)))
    if not diff:
        print("无变化：%s" % case["用例ID"])
        return 0
    for key, old, new in diff:
        print("- %s：%s → %s" % (key, old or "-", new or "-"))
    if dry_run:
        print("[dry-run] 未写入清单")
        return 0
    if "场景分类" in pending:
        dirname, created = ensure_category_dir(module, pending["场景分类"])
        print("  分类目录：%s%s" % (dirname, "（新建）" if created else ""))
    for key, _old, _new in diff:
        cells[key] = _norm_cell(key, pending[key])
    lines[lineno] = _row_line([cells[c] for c in COLUMNS])
    write_text(manifest_path(module), "\n".join(lines).rstrip("\n") + "\n")
    sync_manifest([module])
    print("已更新清单：%s（%s）" % (case["用例ID"], ", ".join(k for k, _, _ in diff)))
    if any(k == "检查点" for k, _, _ in diff):
        print(
            "提示：清单检查点是期望描述，脚本实际以 checkpoint() 输出为准；需同步行为请改脚本。"
        )
    return 0


def run_suite(
    cases, env=None, dry_run=False, continue_on_fail=False, timeout=1800, record=True
):
    if not cases:
        print("没有匹配的用例（放宽 --module/--status/--category/--ids 条件）")
        return 0
    if dry_run:
        print("[dry-run] 计划执行 %d 条：" % len(cases))
        for c in cases:
            print(
                "  - %s（%s/%s）%s → %s"
                % (
                    c.get("用例ID"),
                    c.get("模块"),
                    c.get("场景分类"),
                    c.get("场景名"),
                    c.get("脚本路径"),
                )
            )
        return 0
    started = time.time()
    results = []
    for idx, case in enumerate(cases, 1):
        print("\n[%d/%d] %s" % (idx, len(cases), case.get("用例ID")))
        code, summary = run_case(case, env=env, timeout=timeout)
        result = summary["result"] if summary else "FAIL"
        if summary and record:
            record_run(case, result)
        failed_cp = [
            cp["name"]
            for cp in (summary or {}).get("checkpoints", [])
            if cp["status"] == "FAIL"
        ]
        results.append(
            {
                "case_id": case.get("用例ID"),
                "module": case.get("模块"),
                "category": case.get("场景分类"),
                "scene": case.get("场景名"),
                "result": result,
                "exit_code": code,
                "duration_seconds": round(
                    (summary or {}).get("duration_seconds", 0), 1
                ),
                "failed_checkpoints": failed_cp,
                "log": (summary or {}).get("log", ""),
            }
        )
        if result != "PASS" and not continue_on_fail:
            print("失败即停（--continue-on-fail 可继续）")
            break
    total = len(results)
    passed = sum(1 for r in results if r["result"] == "PASS")
    print("\n=== 回归汇总 ===")
    print("%-22s %-6s %8s  %s" % ("用例ID", "结果", "耗时", "失败检查点"))
    for r in results:
        print(
            "%-22s %-6s %7ss  %s"
            % (
                r["case_id"],
                r["result"],
                r["duration_seconds"],
                "、".join(r["failed_checkpoints"]) or "-",
            )
        )
    print(
        "合计：%d 条，PASS %d，非 PASS %d，总耗时 %.1fs"
        % (total, passed, total - passed, time.time() - started)
    )
    log_dir = root() / "Log" / "cases" / datetime.now().strftime("%Y%m%d")
    log_dir.mkdir(parents=True, exist_ok=True)
    suite_path = log_dir / ("suite_%s.json" % datetime.now().strftime("%H%M%S"))
    write_text(
        suite_path,
        json.dumps(
            {
                "started_at": datetime.fromtimestamp(started).isoformat(
                    timespec="seconds"
                ),
                "finished_at": datetime.now().isoformat(timespec="seconds"),
                "total": total,
                "passed": passed,
                "results": results,
            },
            ensure_ascii=False,
            indent=2,
        ),
    )
    print("汇总：%s" % str(suite_path.relative_to(root())).replace("\\", "/"))
    return 0 if passed == total else 1


def sync_index():
    rows, _ = _load_index()
    by_module = {strip_md(r.get("模块")): r for r in rows}
    scopes = {rec.get("dir"): rec for rec in knowledge_scopes()}
    for module in module_names():
        cases = module_manifest_rows(module)
        dates = [
            c.get("最近验证", "")
            for c in cases
            if re.match(r"\d{4}-\d{2}-\d{2}", c.get("最近验证", ""))
        ]
        last = max(dates) if dates else datetime.now().strftime("%Y-%m-%d")
        rec = by_module.get(module, {})
        scope = scopes.get(module, {})
        merged = {
            "模块": module,
            "scope": rec.get("scope") or scope.get("id") or "-",
            "类型": rec.get("类型")
            or ("系统" if scope.get("type") == "system" else "模块"),
            "用例目录": "`场景脚本库/%s/`" % module,
            "清单": "[%s](%s/%s)" % (MANIFEST_NAME, module, MANIFEST_NAME),
            "状态": rec.get("状态") or "维护中",
            "用例数": str(len(cases)),
            "最近更新": last,
        }
        by_module[module] = merged
        register_module(
            module,
            merged["scope"],
            merged["类型"],
            merged["状态"],
            len(cases),
            last,
        )
    return 0


def render_template(module, scope_id, prefix, skip_sample=True):
    tpl_path = case_root() / TEMPLATE_REL
    text = read_text(tpl_path)
    text = (
        text.replace("{{MODULE}}", module)
        .replace("{{MODULE_ID}}", scope_id or "-")
        .replace("{{ID_PREFIX}}", prefix)
        .replace("{{TODAY}}", datetime.now().strftime("%Y-%m-%d"))
        .replace("{{DEFAULT_ENV}}", default_env_name() or "uat")
    )
    if skip_sample:
        text = "\n".join(line for line in text.splitlines() if "示例" not in line)
        text = re.sub(r"<!-- 长步骤.*?-->", "", text, flags=re.S)
    return text.rstrip() + "\n"


def new_module(
    name, directory=None, scope_id="", scope_type="module", force=False, dry_run=False
):
    module = (directory or name or "").strip()
    if not module or any(sep in module for sep in ("/", "\\")) or module in (".", ".."):
        raise SystemExit("模块目录名非法：%s" % module)
    target = module_dir(module)
    manifest = manifest_path(module)
    prefix = id_prefix(scope_id, module)
    actions = []
    if not target.exists():
        actions.append("创建目录 %s" % target)
    for cat in ("01-通用",):
        actions.append("确保分类目录 %s" % (target / cat))
    if not manifest.exists():
        actions.append("生成清单 %s" % manifest)
    actions.append("登记/更新 %s" % (case_root() / INDEX_NAME))
    if dry_run:
        print(
            "[dry-run] 模块：%s（scope=%s，ID 前缀=%s）"
            % (module, scope_id or "-", prefix)
        )
        for act in actions:
            print("  - " + act)
        return 0

    (target / "01-通用").mkdir(parents=True, exist_ok=True)
    if manifest.exists() and not force:
        print("清单已存在，仅更新模块索引：%s" % manifest)
    else:
        write_text(manifest, render_template(module, scope_id, prefix))
        print("已生成清单：%s" % manifest)
    register_module(
        module, scope_id, scope_type, count=len(module_manifest_rows(module))
    )
    print("已登记模块索引：%s" % (case_root() / INDEX_NAME))
    _ensure_ui_map(scope_id, module)
    return 0


def _ensure_ui_map(scope_id, module):
    """确保该模块所属知识库具备 ui-map 骨架（与 kb.py init 保持一致）。"""
    try:
        try:
            from . import kb as _kb
            from . import uimap as _uimap
        except ImportError:
            import kb as _kb
            import uimap as _uimap

        recs = _kb.load_registry()
        rec = None
        if scope_id:
            rec = next((r for r in recs if r.get("id") == scope_id), None)
        if rec is None:
            rec = next(
                (r for r in recs if r.get("dir") == module or r.get("name") == module),
                None,
            )
        if rec is None:
            print(
                "  [提示] 未找到知识库 scope（%s），未创建 ui-map；"
                "可稍后执行 uimap.py init --scope <scope>" % (scope_id or module)
            )
            return
        directory, _doc, pages = _uimap.ensure_scope(rec)
        print("  控件地图：%s（页面 %d）" % (directory, pages))
        try:
            from . import graphlib as _graphlib
        except ImportError:
            import graphlib as _graphlib

        g_dir, _created = _graphlib.ensure_for_scope(rec)
        print("  测试资产图谱：%s" % g_dir)
    except Exception as exc:  # 控件地图联动失败不影响模块创建
        print(
            "  [警告] 页面控件地图/测试资产图谱创建失败：%s；可手动执行 "
            "uimap.py init --scope %s / graphlib.py init --scope %s"
            % (exc, scope_id or module, scope_id or module)
        )


def _parse_output(text):
    result = ""
    checkpoints = []
    for line in text.splitlines():
        m = RESULT_RE.match(line)
        if m:
            result = m.group(1).upper()
            continue
        m = CHECKPOINT_RE.match(line)
        if m:
            checkpoints.append(
                {
                    "name": m.group("name").strip(),
                    "status": m.group("status").upper(),
                    "detail": (m.group("detail") or "").strip(),
                }
            )
    return result, checkpoints


def run_case(case, env=None, dry_run=False, extra=None, timeout=1800):
    script = root() / strip_md(case.get("脚本路径", ""))
    if not script.exists():
        print("脚本不存在：%s" % script)
        return 2, None
    src = read_text(script) if script.suffix == ".py" else ""
    cmd = [sys.executable, "-X", "utf8", str(script)]
    env = env or case.get("默认环境") or default_env_name() or "uat"
    if env and '"--env"' in src:
        cmd += ["--env", env]
    if dry_run:
        if '"--dry-run"' in src:
            cmd.append("--dry-run")
        else:
            print("[提示] 脚本未实现 --dry-run，按原样执行；请确认无写操作风险")
    if extra:
        cmd += list(extra)

    log_dir = root() / "Log" / "cases" / datetime.now().strftime("%Y%m%d")
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%H%M%S")
    log_path = log_dir / ("%s_%s.log" % (case.get("用例ID", "CASE"), stamp))
    started = time.time()
    print("执行：%s" % " ".join(cmd))
    print("日志：%s" % log_path)
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(root()),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env={
                **os.environ,
                "PYTHONIOENCODING": "utf-8",
                "PYTHONUTF8": "1",
            },
        )
        output = (proc.stdout or "") + (proc.stderr or "")
        code = proc.returncode
    except subprocess.TimeoutExpired as exc:
        output = (exc.stdout or "") + "\n[timeout] 超过 %ss" % timeout
        if isinstance(output, bytes):
            output = output.decode("utf-8", "replace")
        code = 124
    duration = round(time.time() - started, 1)
    write_text(log_path, output)

    parsed, checkpoints = _parse_output(output)
    result = parsed or ("PASS" if code == 0 else "FAIL")
    summary = {
        "case_id": case.get("用例ID"),
        "module": case.get("模块"),
        "scene": case.get("场景名"),
        "command": cmd,
        "env": env,
        "dry_run": dry_run,
        "exit_code": code,
        "result": result,
        "contract": bool(parsed or checkpoints),
        "checkpoints": checkpoints,
        "duration_seconds": duration,
        "log": str(log_path.relative_to(root())).replace("\\", "/"),
        "finished_at": datetime.now().isoformat(timespec="seconds"),
    }
    summary_path = log_path.with_suffix(".json")
    write_text(summary_path, json.dumps(summary, ensure_ascii=False, indent=2))

    print("")
    print("=== 场景用例执行结果 ===")
    print("- 用例：%s（%s）" % (case.get("用例ID"), case.get("场景名")))
    print("- 结果：%s（退出码 %s，耗时 %ss）" % (result, code, duration))
    for cp in checkpoints:
        print("  · %s：%s %s" % (cp["name"], cp["status"], cp["detail"]))
    if not checkpoints:
        print("  · 检查点：未输出（脚本尚未接入契约，按退出码判定）")
    print("- 日志：%s" % summary["log"])
    print("- 摘要：%s" % str(summary_path.relative_to(root())).replace("\\", "/"))
    return (0 if result == "PASS" else 2 if result == "BLOCKED" else 1), summary


def validate(strict_dir=False):
    problems = []
    warnings = []
    scopes = knowledge_scopes()
    registered = {strip_md(r.get("模块", "")): r for r in _load_index()[0]}
    dirs = set(module_names())

    if not (case_root() / INDEX_NAME).exists():
        problems.append("缺少模块索引：%s" % (case_root() / INDEX_NAME))

    for rec in scopes:
        module = rec.get("dir") or rec.get("name")
        if module not in dirs:
            problems.append(
                "知识库模块缺少用例目录：%s（应运行 caselib new-module --name %s --scope %s）"
                % (module, module, rec.get("id"))
            )
            continue
        if not manifest_path(module).exists():
            problems.append("模块缺少清单：%s" % manifest_path(module))
        if module not in registered:
            problems.append("模块未登记 00-模块索引.md：%s" % module)

    for module in dirs:
        if module not in registered:
            problems.append("目录未在 00-模块索引.md 登记：%s" % module)
        manifest = manifest_path(module)
        if not manifest.exists():
            problems.append("模块缺少清单：%s" % manifest)
            continue
        blocks = parse_tables(manifest, required="用例ID", skip_overview=True)
        text = read_text(manifest)
        if OVERVIEW_START not in text or OVERVIEW_END not in text:
            problems.append(
                "%s 缺少场景总览标记块（运行 caselib.py sync-manifest 生成）" % manifest
            )
        if render_manifest(module) != text:
            problems.append(
                "%s 场景总览/分类分节与数据不一致（运行 caselib.py sync-manifest 刷新）"
                % manifest
            )
        if not blocks:
            continue
        rows = []
        for block in blocks:
            missing = [c for c in COLUMNS if c not in block["columns"]]
            if missing:
                problems.append("%s 表头缺列：%s" % (manifest, "、".join(missing)))
            rows.extend(block["rows"])
        text_lines = text.splitlines()
        seen = set()
        for row in rows:
            item = {k: strip_md(v) for k, v in row.items() if k != "_line"}
            cid = item.get("用例ID", "")
            if not cid:
                continue
            if cid in seen:
                problems.append("%s 用例ID 重复：%s" % (module, cid))
            seen.add(cid)
            cat = item.get("场景分类", "")
            if not cat:
                problems.append("%s 缺少场景分类：%s" % (module, cid))
            else:
                head = text_lines[: row["_line"]]
                heading = ""
                for prev in reversed(head):
                    if prev.startswith("### "):
                        heading = prev[4:].strip()
                        break
                if heading and not heading.startswith(cat):
                    problems.append(
                        "%s 行分类与所在小节不一致：%s（小节=### %s，行=%s）"
                        % (module, cid, heading, cat)
                    )
            if not re.match(r"^CASE-[A-Z0-9]+-[A-Z0-9]+-\d{3}$", cid):
                problems.append("%s 用例ID 格式不规范：%s" % (module, cid))
            status = item.get("状态", "")
            if status not in STATUSES:
                problems.append("%s 状态非法（%s）：%s" % (module, status, cid))
            env = item.get("默认环境", "")
            if env and env not in ("sit", "uat"):
                problems.append("%s 默认环境非法（%s）：%s" % (module, env, cid))
            script = item.get("脚本路径", "")
            if not script:
                problems.append("%s 缺少脚本路径：%s" % (module, cid))
            else:
                spath = root() / script
                if not spath.exists():
                    problems.append("%s 脚本不存在：%s → %s" % (module, cid, script))
                elif spath.suffix.lower() != ".py":
                    problems.append("%s 脚本不是 .py：%s" % (module, cid))

        present = category_dirs(module)
        cat_abbrs = {}
        for row in rows:
            item = {k: strip_md(v) for k, v in row.items() if k != "_line"}
            cat = item.get("场景分类", "")
            if not cat:
                continue
            m = CASE_ID_RE.match(item.get("用例ID", ""))
            if m:
                cat_abbrs.setdefault(cat, set()).add(m.group(2))
        for cat in cat_abbrs:
            if cat in present:
                continue
            msg = (
                "%s 分类目录缺失：%s（应在 %s/%s/；先运行 caselib.py new-category --module %s --name %s）"
                % (module, cat, module, "NN-" + cat, module, cat)
            )
            (problems if strict_dir else warnings).append(msg)
        for cat, abbrs in sorted(cat_abbrs.items()):
            if len(abbrs) > 1:
                problems.append(
                    "%s 分类「%s」ID 缩写不一致：%s"
                    % (module, cat, "、".join(sorted(abbrs)))
                )

    print("=== 场景脚本库校验 ===")
    print("模块：%s" % ("、".join(sorted(dirs)) or "无"))
    print("用例：%d 条" % len(load_cases(include_inactive=True)))
    for w in warnings:
        print("  [提示] " + w)
    if problems:
        for p in problems:
            print("  [问题] " + p)
        print("校验失败：%d 项" % len(problems))
        return 1
    print("校验通过")
    return 0


def cmd_list(args):
    cases = load_cases(include_inactive=True)
    if args.module:
        cases = [c for c in cases if c["模块"] == args.module]
    if args.status:
        cases = [c for c in cases if c.get("状态") == args.status]
    if args.json:
        print(json.dumps(cases, ensure_ascii=False, indent=2))
        return 0
    print(
        "%-22s %-4s %-10s %-34s %-6s %s"
        % ("用例ID", "模块", "分类", "场景名", "状态", "脚本")
    )
    for c in cases:
        print(
            "%-22s %-4s %-10s %-34s %-6s %s"
            % (
                c.get("用例ID", ""),
                c.get("模块", ""),
                c.get("场景分类", ""),
                c.get("场景名", "")[:34],
                c.get("状态", ""),
                Path(c.get("脚本路径", "")).name,
            )
        )
    print("共 %d 条" % len(cases))
    return 0


def cmd_match(args):
    cases = load_cases(include_inactive=args.include_inactive)
    if args.module:
        cases = [c for c in cases if c["模块"] == args.module]
    scored = []
    for c in cases:
        if not args.include_inactive and c.get("状态") in ("已废弃", "重复"):
            continue
        score = _score(args.query, c)
        if score >= args.threshold:
            scored.append((score, c))
    rank = {"可用": 0, "待验证": 1, "重复": 2, "已废弃": 3}
    scored.sort(
        key=lambda x: (rank.get(x[1].get("状态"), 9), -x[0], x[1].get("用例ID", ""))
    )
    scored = scored[: args.top]
    if args.json:
        print(
            json.dumps(
                [{"score": s, **c} for s, c in scored], ensure_ascii=False, indent=2
            )
        )
        return 0
    if not scored:
        print(
            "未匹配到场景用例（阈值 %s）。可放宽 --threshold 或登记新用例。"
            % args.threshold
        )
        return 0
    for s, c in scored:
        print(
            "[%3d] %s（%s/%s）%s"
            % (s, c.get("用例ID"), c.get("模块"), c.get("场景分类"), c.get("场景名"))
        )
        print("      脚本：%s" % c.get("脚本路径"))
        if c.get("检查点"):
            print("      检查点：%s" % c.get("检查点"))
        print(
            "      状态：%s｜最近验证：%s" % (c.get("状态"), c.get("最近验证") or "-")
        )
    print("提示：命中后执行 python WebTools/common/caselib.py run <用例ID> [--dry-run]")
    return 0


def cmd_show(args):
    case = find_case(args.case_id)
    if not case:
        print("未找到用例：%s" % args.case_id)
        return 1
    for key in COLUMNS + ["模块", "清单路径"]:
        print("%s：%s" % (key, case.get(key, "")))
    manifest = manifest_path(case["模块"])
    text = read_text(manifest)
    m = re.search(r"(?ms)^###\s*%s\b.*?(?=^###\s|\Z)" % re.escape(case["用例ID"]), text)
    if m:
        print("\n" + m.group(0).strip())
    return 0


def record_run(case, result, when=None):
    """把执行结果回填到模块清单：最近验证=日期+结果；待验证跑通后置为可用。"""
    module = case.get("模块")
    cid = case.get("用例ID")
    if not module or not cid:
        return False
    manifest = manifest_path(module)
    if not manifest.exists():
        return False
    lines = read_text(manifest).splitlines()
    hit = None
    for block in parse_tables(manifest, required="用例ID", skip_overview=True):
        if "最近验证" not in block["columns"]:
            continue
        for row in block["rows"]:
            if strip_md(row.get("用例ID")) == cid:
                hit = (row, block["columns"])
                break
        if hit:
            break
    if not hit:
        return False
    row, columns = hit
    idx_verify = columns.index("最近验证")
    idx_status = columns.index("状态") if "状态" in columns else -1
    stamp = (when or datetime.now()).strftime("%Y-%m-%d")
    lineno = row["_line"]
    cells = _split_row(lines[lineno])
    if len(cells) < len(columns):
        cells += [""] * (len(columns) - len(cells))
    cells[idx_verify] = "%s %s" % (stamp, result)
    if result == "PASS" and idx_status >= 0 and strip_md(cells[idx_status]) == "待验证":
        cells[idx_status] = "可用"
    lines[lineno] = "| " + " | ".join(cells) + " |"
    write_text(manifest, "\n".join(lines).rstrip("\n") + "\n")
    sync_manifest([module])
    return True


def cmd_run(args):
    case = find_case(args.case_id)
    if not case:
        print("未找到用例：%s" % args.case_id)
        return 1
    code, summary = run_case(
        case,
        env=args.env,
        dry_run=args.dry_run,
        extra=args.extra,
        timeout=args.timeout,
    )
    if summary and not getattr(args, "no_record", False):
        if record_run(case, summary["result"]):
            print("- 已回填清单：%s / %s" % (case.get("用例ID"), summary["result"]))
    return code


def cmd_new_module(args):
    return new_module(
        args.name,
        directory=args.dir,
        scope_id=args.scope or "",
        scope_type=args.type,
        force=args.force,
        dry_run=args.dry_run,
    )


def cmd_new_category(args):
    return new_category(
        args.module, args.name, directory=args.dir, dry_run=args.dry_run
    )


def cmd_add_case(args):
    return add_case(
        args.module,
        args.name,
        args.script,
        category=args.category,
        abbr=args.abbr,
        keywords=args.keywords,
        checkpoints=args.checkpoints,
        env=args.env,
        status=args.status,
        precondition=args.precondition,
        dry_run=args.dry_run,
    )


def cmd_update(args):
    changes = {
        "场景名": args.name,
        "触发关键词": args.keywords,
        "检查点": args.checkpoints,
        "状态": args.status,
        "默认环境": args.env,
        "前置/参数": args.precondition,
        "场景分类": args.category,
        "脚本路径": args.script,
    }
    return update_case(args.case_id, changes, dry_run=args.dry_run)


def cmd_run_suite(args):
    cases = load_cases(include_inactive=args.include_inactive)
    if args.ids:
        wanted = {c.strip().upper() for c in args.ids.split(",") if c.strip()}
        cases = [c for c in cases if c.get("用例ID", "").upper() in wanted]
    if args.module:
        cases = [c for c in cases if c.get("模块") == args.module]
    if args.status:
        cases = [c for c in cases if c.get("状态") == args.status]
    if args.category:
        cases = [c for c in cases if c.get("场景分类") == args.category]
    if args.top:
        cases = cases[: args.top]
    return run_suite(
        cases,
        env=args.env,
        dry_run=args.dry_run,
        continue_on_fail=args.continue_on_fail,
        timeout=args.timeout,
        record=not args.no_record,
    )


def cmd_sync_index(args):
    return sync_index()


def cmd_sync_manifest(args):
    modules = [args.module] if args.module else None
    return sync_manifest(modules, check=args.check)


def cmd_validate(args):
    return validate(strict_dir=getattr(args, "strict_dir", False))


def cmd_stats(args):
    cases = load_cases(include_inactive=True)
    modules = {}
    for c in cases:
        modules.setdefault(c["模块"], {"total": 0, "状态": {}})
        modules[c["模块"]]["total"] += 1
        status = c.get("状态", "未知")
        modules[c["模块"]]["状态"][status] = (
            modules[c["模块"]]["状态"].get(status, 0) + 1
        )
    if args.json:
        print(json.dumps(modules, ensure_ascii=False, indent=2))
        return 0
    for module, info in sorted(modules.items()):
        detail = "，".join("%s %d" % (k, v) for k, v in sorted(info["状态"].items()))
        print("%s：%d 条（%s）" % (module, info["total"], detail))
    print("合计：%d 条" % len(cases))
    return 0


def build_parser():
    p = argparse.ArgumentParser(description="场景脚本库：场景清单检索、执行与模块管理")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("list", help="列出场景用例")
    a.add_argument("--module")
    a.add_argument("--status", choices=STATUSES)
    a.add_argument("--json", action="store_true")
    a.set_defaults(func=cmd_list)

    b = sub.add_parser("match", help="按意图匹配场景用例")
    b.add_argument("--query", required=True)
    b.add_argument("--module")
    b.add_argument("--threshold", type=int, default=25)
    b.add_argument("--top", type=int, default=5)
    b.add_argument("--include-inactive", action="store_true")
    b.add_argument("--json", action="store_true")
    b.set_defaults(func=cmd_match)

    c = sub.add_parser("show", help="查看用例详情")
    c.add_argument("case_id")
    c.set_defaults(func=cmd_show)

    d = sub.add_parser("run", help="执行场景用例脚本并解析检查点")
    d.add_argument("case_id")
    d.add_argument("--env", choices=("sit", "uat"))
    d.add_argument("--dry-run", action="store_true")
    d.add_argument("--timeout", type=int, default=1800)
    d.add_argument("--no-record", action="store_true", help="不回填清单的最近验证")
    d.set_defaults(func=cmd_run)

    e = sub.add_parser("new-module", help="新建/补建用例模块目录与清单")
    e.add_argument("--name", required=True)
    e.add_argument("--dir")
    e.add_argument("--scope")
    e.add_argument("--type", default="module", choices=("system", "module"))
    e.add_argument("--force", action="store_true")
    e.add_argument("--dry-run", action="store_true")
    e.set_defaults(func=cmd_new_module)

    f = sub.add_parser("sync-index", help="重算模块索引的用例数与最近更新")
    f.set_defaults(func=cmd_sync_index)

    f2 = sub.add_parser(
        "sync-manifest", help="重算清单的场景总览（统计+导航）与分类分节"
    )
    f2.add_argument("--module", help="只刷新指定模块")
    f2.add_argument("--all", action="store_true", help="刷新全部模块（默认）")
    f2.add_argument("--check", action="store_true", help="只检查是否过期，不写文件")
    f2.set_defaults(func=cmd_sync_manifest)

    f3 = sub.add_parser(
        "new-category", help="新建分类目录（未归档场景固定 99-未归档场景）"
    )
    f3.add_argument("--module", required=True)
    f3.add_argument("--name", required=True)
    f3.add_argument("--dir", help="自定义目录名（如 09-用印）")
    f3.add_argument("--dry-run", action="store_true")
    f3.set_defaults(func=cmd_new_category)

    f4 = sub.add_parser("add-case", help="登记一条用例（自动 ID/目录/插行/刷新总览）")
    f4.add_argument("--module", required=True)
    f4.add_argument("--name", required=True)
    f4.add_argument("--script", required=True)
    f4.add_argument("--category", help="默认 未归档场景")
    f4.add_argument("--abbr", help="分类 ID 缩写（新分类必填）")
    f4.add_argument("--keywords", default="")
    f4.add_argument("--checkpoints", default="")
    f4.add_argument("--env", choices=("sit", "uat"))
    f4.add_argument("--status", default="待验证", choices=STATUSES)
    f4.add_argument("--precondition", default="按脚本内参数")
    f4.add_argument("--dry-run", action="store_true")
    f4.set_defaults(func=cmd_add_case)

    f5 = sub.add_parser("update", help="修改用例清单字段（只改描述，不动脚本）")
    f5.add_argument("case_id")
    f5.add_argument("--name")
    f5.add_argument("--keywords")
    f5.add_argument("--checkpoints")
    f5.add_argument("--status", choices=STATUSES)
    f5.add_argument("--env", choices=("sit", "uat"))
    f5.add_argument("--precondition")
    f5.add_argument("--category")
    f5.add_argument("--script")
    f5.add_argument("--dry-run", action="store_true")
    f5.set_defaults(func=cmd_update)

    f6 = sub.add_parser("run-suite", help="批量回归执行（单条仍用 run）")
    f6.add_argument("--module")
    f6.add_argument("--status", choices=STATUSES)
    f6.add_argument("--category")
    f6.add_argument(
        "--ids", help="逗号分隔的用例ID，如 CASE-CON-SUB-001,CASE-CON-UNC-001"
    )
    f6.add_argument("--top", type=int)
    f6.add_argument("--env", choices=("sit", "uat"))
    f6.add_argument("--timeout", type=int, default=1800)
    f6.add_argument("--dry-run", action="store_true")
    f6.add_argument("--continue-on-fail", action="store_true")
    f6.add_argument("--no-record", action="store_true")
    f6.add_argument("--include-inactive", action="store_true")
    f6.set_defaults(func=cmd_run_suite)

    g = sub.add_parser("validate", help="校验模块/清单/脚本一致性")
    g.add_argument("--strict-dir", action="store_true", help="分类目录缺失按错误处理")
    g.set_defaults(func=cmd_validate)

    h = sub.add_parser("stats", help="按模块统计")
    h.add_argument("--json", action="store_true")
    h.set_defaults(func=cmd_stats)
    return p


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    extra = []
    if argv and argv[0] == "run" and "--" in argv:
        split = argv.index("--")
        extra, argv = argv[split + 1 :], argv[:split]
    args = build_parser().parse_args(argv)
    args.extra = extra
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
