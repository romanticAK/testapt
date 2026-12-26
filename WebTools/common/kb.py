# -*- coding: utf-8 -*-
"""知识库工具：多知识库作用域、结构化写入、查重、检索、体检与回滚。

设计要点：
- 支持一个项目多个知识库（系统级 / 模块级），每个库都是 knowledge.root 下的一个子目录；
- 知识库根目录下只允许出现库子目录（禁止散落文件）；
- 库列表内嵌在配置的 knowledge.scopes 段，不另建 registry 文件；
- 多库清单由 `kb.py scopes` 直接输出，不落 INDEX 文件；
- 所有知识写入走本脚本，禁止直接编辑知识库文件；
- 写入前自动快照到 .kb_history/<scope>/，并提供 JSONL 变更流水（替代 git）；
- 强制 UTF-8、验证日期、来源，重复标题拒绝写入；
- 条目统一追加到各文件的「## 知识条目」小节，人工模板不受影响。

用法：
    python WebTools/common/kb.py scopes
    python WebTools/common/kb.py init --id module-2 --name "招聘" --type module --parent module-1
    python WebTools/common/kb.py add --file 02 --title "审批节点码" --body "..." \\
        --status 已验证 --source "页面抓取" --tags 审批,节点码 [--scope module-2]
    python WebTools/common/kb.py list --file 02
    python WebTools/common/kb.py search --keyword 审批 [--all]
    python WebTools/common/kb.py lint [--days 30] [--all]
    python WebTools/common/kb.py stale --days 30 [--all]
    python WebTools/common/kb.py history [--n 20] [--all]
    python WebTools/common/kb.py restore --file 02-业务规则.md [--ts 20261128-153000]
    python WebTools/common/kb.py stats [--all]
"""

import argparse
import hashlib
import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

try:
    from .config import config_path, load_config, project_root, reload_config
except ImportError:  # 允许 python WebTools/common/kb.py 直接运行
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from common.config import config_path, load_config, project_root, reload_config

SECTION = "## 知识条目"
STATUSES = ("已验证", "待验证", "已过期")
HEADER_RE = re.compile(r"^### (?P<id>KB-\d{8}-\d{3}) (?P<title>.+?)\s*$")
META_RE = re.compile(
    r"^-\s*(?P<key>状态|验证日期|来源|证据|标签)[:：]\s*(?P<value>.*)$"
)
SCOPE_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
TPL_RE = re.compile(r"\[\[([A-Z0-9_]+)\]\]")
SCOPE_FIELDS = ("id", "name", "type", "dir", "parent", "env", "note")
TEMPLATE_KB_DIR = Path(__file__).resolve().parent / "kb_templates"

_CURRENT = {"scope": None}


def root():
    return project_root()


def kb_root():
    """知识库根目录：knowledge.root > paths.knowledge_base > 系统知识库。"""
    cfg = load_config()
    knowledge = cfg.get("knowledge") or {}
    rel = knowledge.get("root") or (cfg.get("paths") or {}).get(
        "knowledge_base", "系统知识库"
    )
    p = Path(rel)
    return p if p.is_absolute() else root() / p


def knowledge_section():
    """配置中的 knowledge 段（root / default_scope / scopes）。"""
    return load_config().get("knowledge") or {}


def _norm_scope(item):
    sid = str(item.get("id") or "").strip()
    if not sid:
        return None
    return {
        "id": sid,
        "name": str(item.get("name") or sid).strip(),
        "type": str(item.get("type") or "system").strip(),
        "dir": str(item.get("dir") or sid).strip(),
        "parent": (str(item.get("parent")).strip() if item.get("parent") else None),
        "env": (str(item.get("env")).strip() if item.get("env") else None),
        "note": str(item.get("note") or "").strip(),
    }


def load_registry():
    """读取 knowledge.scopes；未配置时返回空列表。"""
    scopes = []
    for item in knowledge_section().get("scopes") or []:
        if isinstance(item, dict):
            rec = _norm_scope(item)
            if rec:
                scopes.append(rec)
    legacy = [rec for rec in scopes if rec["dir"] in (".", "", "/", "\\")]
    if legacy:
        raise SystemExit(
            "知识库 %s 的 dir 指向根目录，已不再支持；"
            "请把该库文件移入子目录，并把 dir 改成子目录名"
            % ", ".join(rec["id"] for rec in legacy)
        )
    return scopes


def _indent_of(line):
    return len(line) - len(line.lstrip(" "))


def _section_bounds(lines, key):
    start = None
    for index, line in enumerate(lines):
        if line.rstrip() == "%s:" % key:
            start = index
            break
    if start is None:
        return None, None
    end = len(lines)
    for index in range(start + 1, len(lines)):
        raw = lines[index]
        if not raw.strip():
            continue
        if not raw.startswith((" ", "\t")):
            end = index
            break
    return start, end


def _replace_child(lines, start, end, key, block):
    """替换 [start,end) 段内的 `key:` 子块；不存在则追加到段尾。"""
    for index in range(start + 1, end):
        stripped = lines[index].strip()
        if stripped == "%s:" % key or stripped.startswith("%s: " % key):
            cursor = index + 1
            base = _indent_of(lines[index])
            while cursor < end:
                if not lines[cursor].strip():
                    cursor += 1
                    continue
                if _indent_of(lines[cursor]) <= base:
                    break
                cursor += 1
            return lines[:index] + block + lines[cursor:]
    tail = end
    while tail > start + 1 and not lines[tail - 1].strip():
        tail -= 1
    return lines[:tail] + block + lines[tail:]


def _dump_scope_lines(scopes):
    if not scopes:
        return ["  scopes: []"]
    lines = ["  scopes:"]
    for rec in scopes:
        first = True
        for key in SCOPE_FIELDS:
            value = rec.get(key)
            if value is None or value == "":
                continue
            prefix = "    - " if first else "      "
            text = str(value).replace("\\", "\\\\").replace('"', '\\"')
            lines.append('%s%s: "%s"' % (prefix, key, text))
            first = False
        if first:
            lines.append('    - id: "%s"' % rec["id"])
    return lines


def save_registry(scopes, default_scope=None):
    """把 scopes 写回配置的 knowledge.scopes 段，保留其余内容与注释。"""
    path = config_path()
    text = _read(path) if path.exists() else ""
    lines = text.splitlines()
    start, end = _section_bounds(lines, "knowledge")
    if start is None:
        if lines and lines[-1].strip():
            lines.append("")
        lines.append("knowledge:")
        start, end = len(lines) - 1, len(lines)
    lines = _replace_child(lines, start, end, "scopes", _dump_scope_lines(scopes))
    if default_scope:
        start, end = _section_bounds(lines, "knowledge")
        lines = _replace_child(
            lines,
            start,
            end,
            "default_scope",
            ['  default_scope: "%s"' % default_scope],
        )
    _write(path, "\n".join(lines) + "\n")
    reload_config()


def _lookup(token, scopes):
    token = str(token or "").strip()
    if not token:
        raise SystemExit("缺少 --scope 参数")
    for rec in scopes:
        if token in (rec["id"], rec["name"], rec["dir"]):
            return rec
    candidate = Path(token)
    if not candidate.is_absolute():
        candidate = root() / token
    try:
        resolved = candidate.resolve()
    except OSError:
        resolved = candidate
    for rec in scopes:
        if scope_dir(rec).resolve() == resolved:
            return rec
    raise SystemExit(
        "未找到知识库 scope：%s（可用：%s）"
        % (token, ", ".join(rec["id"] for rec in scopes))
    )


def current_scope():
    scopes = load_registry()
    if not scopes:
        raise SystemExit(
            "尚未配置知识库：请在 %s 下先建一个库，例如 "
            "kb.py init --id module-1 --name 模块1" % kb_root()
        )
    token = _CURRENT.get("scope")
    if token:
        return _lookup(token, scopes)
    default_id = knowledge_section().get("default_scope")
    if default_id:
        return _lookup(default_id, scopes)
    return scopes[0]


def set_scope(token):
    _CURRENT["scope"] = str(token).strip() if token else None


def scope_dir(rec=None):
    rec = rec or current_scope()
    rel = str(rec.get("dir") or rec["id"]).strip()
    if rel in (".", "", "/", "\\"):
        raise SystemExit(
            "知识库 %s 的 dir 指向根目录，已不再支持；请改用子目录名" % rec["id"]
        )
    return kb_root() / rel


def kb_dir(rec=None):
    return scope_dir(rec)


def history_dir(rec=None):
    return root() / ".kb_history" / (rec or current_scope())["id"]


def journal_path(rec=None):
    return history_dir(rec) / "journal.jsonl"


def _read(path):
    text = Path(path).read_text(encoding="utf-8-sig")
    return text.replace("\r\n", "\n")


def _write(path, text):
    Path(path).write_text(text, encoding="utf-8", newline="\n")


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def kb_files(rec=None):
    directory = kb_dir(rec)
    if not directory.exists():
        return []
    return sorted(p for p in directory.glob("0*.md") if p.is_file())


def resolve_file(token, rec=None):
    """支持 02 / 02-业务规则 / 02-业务规则.md 三种写法。"""
    token = (token or "").strip()
    if not token:
        raise SystemExit("缺少 --file 参数")
    for p in kb_files(rec):
        if p.name == token or p.stem == token or p.name.startswith(token):
            return p
    raise SystemExit(
        "找不到知识库文件：%s（可选项：%s）"
        % (token, ", ".join(p.stem for p in kb_files(rec)))
    )


def parse_entries(path):
    """解析单个文件中的知识条目。"""
    entries = []
    current = None
    body = []
    for line in _read(path).split("\n"):
        m = HEADER_RE.match(line)
        if m:
            if current:
                current["body"] = "\n".join(body).strip()
                entries.append(current)
            current = {
                "id": m.group("id"),
                "title": m.group("title"),
                "status": "",
                "date": "",
                "source": "",
                "evidence": "",
                "tags": [],
                "body": "",
                "file": Path(path).name,
            }
            body = []
            continue
        if current is None:
            continue
        meta = META_RE.match(line)
        if meta:
            key, value = meta.group("key"), meta.group("value").strip()
            if key == "状态":
                current["status"] = value
            elif key == "验证日期":
                current["date"] = value
            elif key == "来源":
                current["source"] = value
            elif key == "证据":
                current["evidence"] = value
            else:
                current["tags"] = [t.strip() for t in value.split(",") if t.strip()]
        else:
            body.append(line)
    if current:
        current["body"] = "\n".join(body).strip()
        entries.append(current)
    return entries


def all_entries(rec=None):
    out = []
    for p in kb_files(rec):
        out.extend(parse_entries(p))
    return out


def _norm_title(title):
    return re.sub(r"[\s`*_（）()\[\]【】:：,，.。\-—]+", "", title or "").lower()


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def _next_id(entries):
    stamp = datetime.now().strftime("%Y%m%d")
    used = [
        int(e["id"].split("-")[-1])
        for e in entries
        if e["id"].startswith("KB-%s-" % stamp)
    ]
    return "KB-%s-%03d" % (stamp, (max(used) + 1) if used else 1)


def _snapshot(path, stamp):
    target = history_dir() / stamp
    target.mkdir(parents=True, exist_ok=True)
    shutil.copy2(path, target / path.name)
    return target / path.name


def _journal(record):
    record.setdefault("scope", current_scope()["id"])
    path = journal_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def _append_daily_log(entry, file_name):
    log_file = kb_dir() / "06-学习日志.md"
    if not log_file.exists():
        return
    text = _read(log_file)
    if "## 变更流水" not in text:
        text = (
            text.rstrip("\n")
            + "\n\n## 变更流水\n\n> 由 kb.py 自动追加，人工可补充说明。\n"
        )
    line = "- %s %s `%s` → %s：%s\n" % (
        _today(),
        entry["id"],
        entry["status"],
        file_name,
        entry["title"],
    )
    _write(log_file, text.rstrip("\n") + "\n" + line)


def scope_tag():
    return "[%s]" % current_scope()["id"]


def cmd_add(args):
    path = resolve_file(args.file)
    body = args.body
    if body == "-":
        body = sys.stdin.read()
    if not body or not body.strip():
        raise SystemExit("--body 不能为空（可传 - 从 stdin 读取）")
    if args.status not in STATUSES:
        raise SystemExit("--status 必须是：%s" % " / ".join(STATUSES))

    entries = all_entries()
    norm = _norm_title(args.title)
    for e in entries:
        if _norm_title(e["title"]) == norm:
            raise SystemExit(
                "重复标题，已存在于 %s `%s`：%s" % (e["file"], e["id"], e["title"])
            )
    for e in entries:
        if e["body"].strip() == body.strip():
            raise SystemExit("重复内容，已存在于 %s `%s`" % (e["file"], e["id"]))

    entry_id = _next_id(entries)
    block = [
        "### %s %s" % (entry_id, args.title.strip()),
        "- 状态：%s" % args.status,
        "- 验证日期：%s" % (args.date or _today()),
        "- 来源：%s" % (args.source or "未注明"),
        "- 证据：%s" % (args.evidence or "-"),
        "- 标签：%s"
        % (
            ", ".join(t.strip() for t in (args.tags or "").split(",") if t.strip())
            or "-"
        ),
        "",
        body.strip(),
        "",
    ]

    original = _read(path)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    snap = _snapshot(path, stamp)

    text = original.rstrip("\n")
    if SECTION not in text:
        text += "\n\n%s\n" % SECTION
    text += "\n" + "\n".join(block)
    _write(path, text)

    entry = {
        "id": entry_id,
        "title": args.title.strip(),
        "status": args.status,
        "date": args.date or _today(),
        "source": args.source or "未注明",
        "file": path.name,
    }
    _journal(
        {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "action": "add",
            "file": path.name,
            "id": entry_id,
            "title": entry["title"],
            "status": entry["status"],
            "source": entry["source"],
            "snapshot": str(snap.relative_to(root())).replace("\\", "/"),
            "before": _sha(original),
            "after": _sha(_read(path)),
        }
    )
    if args.log:
        _append_daily_log(entry, path.name)

    print("%s 已写入 %s → %s" % (scope_tag(), path.name, entry_id))
    print("  标题：%s" % entry["title"])
    print(
        "  状态：%s  日期：%s  来源：%s"
        % (entry["status"], entry["date"], entry["source"])
    )
    print("  快照：%s" % snap.relative_to(root()))
    return 0


def _render_block(entry):
    tags = ", ".join(entry["tags"]) if entry["tags"] else "-"
    return [
        "### %s %s" % (entry["id"], entry["title"]),
        "- 状态：%s" % entry["status"],
        "- 验证日期：%s" % entry["date"],
        "- 来源：%s" % entry["source"],
        "- 证据：%s" % (entry["evidence"] or "-"),
        "- 标签：%s" % tags,
        "",
        entry["body"].strip(),
        "",
    ]


def _locate_block(lines, entry_id):
    start = None
    for i, line in enumerate(lines):
        m = HEADER_RE.match(line)
        if m and m.group("id") == entry_id:
            start = i
            break
    if start is None:
        return None
    end = len(lines)
    for j in range(start + 1, len(lines)):
        if HEADER_RE.match(lines[j]):
            end = j
            break
    return start, end


def cmd_update(args):
    fields = {
        "title": args.title,
        "body": args.body,
        "status": args.status,
        "date": args.date,
        "source": args.source,
        "evidence": args.evidence,
        "tags": args.tags,
    }
    if not any(v is not None for v in fields.values()):
        raise SystemExit("至少提供一个要修改的字段")
    if args.status is not None and args.status not in STATUSES:
        raise SystemExit("--status 必须是：%s" % " / ".join(STATUSES))

    target = None
    for p in kb_files():
        for e in parse_entries(p):
            if e["id"] == args.id:
                target = (p, e)
                break
        if target:
            break
    if not target:
        raise SystemExit("找不到条目：%s" % args.id)

    path, old = target
    entry = {
        "id": old["id"],
        "title": old["title"],
        "status": old["status"],
        "date": old["date"],
        "source": old["source"],
        "evidence": old["evidence"],
        "tags": list(old["tags"]),
        "body": old["body"],
    }
    changed = []
    if args.title is not None:
        entry["title"] = args.title.strip()
        changed.append("title")
    if args.body is not None:
        body = sys.stdin.read() if args.body == "-" else args.body
        entry["body"] = body.strip()
        changed.append("body")
    if args.status is not None:
        entry["status"] = args.status
        changed.append("status")
    if args.date is not None:
        entry["date"] = args.date
        changed.append("date")
    if args.source is not None:
        entry["source"] = args.source
        changed.append("source")
    if args.evidence is not None:
        entry["evidence"] = args.evidence
        changed.append("evidence")
    if args.tags is not None:
        entry["tags"] = [t.strip() for t in args.tags.split(",") if t.strip()]
        changed.append("tags")

    norm = _norm_title(entry["title"])
    for e in all_entries():
        if e["id"] != entry["id"] and _norm_title(e["title"]) == norm:
            raise SystemExit(
                "重复标题，已存在于 %s `%s`：%s" % (e["file"], e["id"], e["title"])
            )

    lines = _read(path).split("\n")
    located = _locate_block(lines, entry["id"])
    if not located:
        raise SystemExit("条目定位失败：%s" % entry["id"])
    start, end = located

    original = "\n".join(lines)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    snap = _snapshot(path, stamp)

    block = _render_block(entry)
    new_lines = lines[:start] + block + lines[end:]
    _write(path, "\n".join(new_lines))

    _journal(
        {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "action": "update",
            "file": path.name,
            "id": entry["id"],
            "title": entry["title"],
            "status": entry["status"],
            "changed": changed,
            "snapshot": str(snap.relative_to(root())).replace("\\", "/"),
            "before": _sha(original),
            "after": _sha(_read(path)),
        }
    )
    if args.log:
        _append_daily_log(entry, path.name)

    print(
        "%s 已更新 %s → %s（%s）"
        % (scope_tag(), path.name, entry["id"], ", ".join(changed))
    )
    print("  标题：%s" % entry["title"])
    print(
        "  状态：%s  日期：%s  来源：%s"
        % (entry["status"], entry["date"], entry["source"])
    )
    print("  快照：%s" % snap.relative_to(root()))
    return 0


def _parse_scope_arg(args):
    token = getattr(args, "scope_global", None) or getattr(args, "scope", None)
    set_scope(token)


def _target_scopes(args):
    """返回要处理的知识库列表；--all 时遍历全部。"""
    wants_all = bool(getattr(args, "all", False))
    return load_registry() if wants_all else [current_scope()]


def cmd_list(args):
    total = 0
    for rec in _target_scopes(args):
        set_scope(rec["id"])
        entries = all_entries()
        if args.file:
            target = resolve_file(args.file).name
            entries = [e for e in entries if e["file"] == target]
        if args.status:
            entries = [e for e in entries if e["status"] == args.status]
        if getattr(args, "all", False):
            print("== %s（%s）" % (rec["id"], rec["name"]))
        if not entries:
            print("（无条目）")
            continue
        for e in entries:
            print(
                "%s  %-6s %-12s %s  %s"
                % (e["id"], e["status"], e["date"], e["file"], e["title"])
            )
        total += len(entries)
        if getattr(args, "all", False):
            print("共 %d 条" % len(entries))
    if getattr(args, "all", False):
        print("合计 %d 条" % total)
    _CURRENT["scope"] = None
    return 0


def cmd_search(args):
    total = 0
    for rec in _target_scopes(args):
        set_scope(rec["id"])
        kw = args.keyword.lower()
        hits = [
            e
            for e in all_entries()
            if kw in e["title"].lower()
            or kw in e["body"].lower()
            or kw in " ".join(e["tags"]).lower()
        ]
        if getattr(args, "all", False):
            print("== %s（%s）" % (rec["id"], rec["name"]))
        if not hits:
            print("未找到包含「%s」的条目" % args.keyword)
            continue
        for e in hits:
            print("%s  %-6s %s  %s" % (e["id"], e["status"], e["file"], e["title"]))
            snippet = " ".join(e["body"].split())
            print("    %s" % snippet[:120])
        total += len(hits)
        print("命中 %d 条" % len(hits))
    if getattr(args, "all", False):
        print("合计命中 %d 条" % total)
    _CURRENT["scope"] = None
    return 0


def _days_between(date_text):
    try:
        d = datetime.strptime(date_text, "%Y-%m-%d").date()
    except Exception:
        return None
    return (datetime.now().date() - d).days


def _lint_one(days):
    problems = 0
    entries = all_entries()
    seen = {}
    for e in entries:
        if not e["status"] or e["status"] not in STATUSES:
            print("[缺状态] %s %s" % (e["id"], e["title"]))
            problems += 1
        if not e["date"]:
            print("[缺验证日期] %s %s" % (e["id"], e["title"]))
            problems += 1
        if not e["source"] or e["source"] == "未注明":
            print("[缺来源] %s %s" % (e["id"], e["title"]))
            problems += 1
        if not e["body"]:
            print("[空正文] %s %s" % (e["id"], e["title"]))
            problems += 1
        norm = _norm_title(e["title"])
        if norm in seen:
            print("[重复标题] %s 与 %s：%s" % (e["id"], seen[norm], e["title"]))
            problems += 1
        else:
            seen[norm] = e["id"]
        if e["status"] == "已验证" and e["date"]:
            age = _days_between(e["date"])
            if age is not None and age > days:
                print(
                    "[超期未验证] %s %s（%s，%d 天）"
                    % (e["id"], e["title"], e["date"], age)
                )
                problems += 1

    for p in kb_files():
        raw = p.read_bytes()
        if raw.startswith(b"\xef\xbb\xbf"):
            print("[编码] %s 带 BOM" % p.name)
            problems += 1
        placeholders = _read(p).count("（待补充）")
        if placeholders:
            print("[待补充] %s 仍有 %d 处占位" % (p.name, placeholders))

    index = kb_dir() / "00-索引.md"
    if index.exists():
        index_text = _read(index)
        for p in kb_files():
            if p.name == "00-索引.md":
                continue
            if p.name not in index_text:
                print("[索引缺失] 00-索引.md 未收录 %s" % p.name)
                problems += 1
        for target in re.findall(r"\]\(([^)]+\.md)\)", index_text):
            if not (kb_dir() / target).exists():
                print("[断链] 00-索引.md → %s" % target)
                problems += 1

    return entries, problems


def cmd_lint(args):
    days = getattr(args, "days", 30)
    total_entries = 0
    total_problems = 0
    scopes = _target_scopes(args)
    for rec in scopes:
        set_scope(rec["id"])
        if getattr(args, "all", False):
            print("== %s（%s）" % (rec["id"], rec["name"]))
        entries, problems = _lint_one(days)
        total_entries += len(entries)
        total_problems += problems
        print("体检完成：条目 %d 条，问题 %d 项" % (len(entries), problems))
    if getattr(args, "all", False):
        print(
            "合计：知识库 %d 个，条目 %d 条，问题 %d 项"
            % (len(scopes), total_entries, total_problems)
        )
    _CURRENT["scope"] = None
    return 1 if total_problems and getattr(args, "strict", False) else 0


def cmd_stale(args):
    total = 0
    for rec in _target_scopes(args):
        set_scope(rec["id"])
        rows = []
        for e in all_entries():
            if e["status"] != "已验证" or not e["date"]:
                continue
            age = _days_between(e["date"])
            if age is not None and age > args.days:
                rows.append((age, e))
        if getattr(args, "all", False):
            print("== %s（%s）" % (rec["id"], rec["name"]))
        if not rows:
            print("无超期条目（阈值 %d 天）" % args.days)
            continue
        for age, e in sorted(rows, reverse=True):
            print("%3d 天  %s  %-6s %s" % (age, e["id"], e["date"], e["title"]))
        print("超期 %d 条，建议重新验证并刷新日期" % len(rows))
        total += len(rows)
    if getattr(args, "all", False):
        print("合计超期 %d 条" % total)
    _CURRENT["scope"] = None
    return 0


def _read_journal(rec):
    path = journal_path(rec)
    if not path.exists():
        legacy = root() / ".kb_history" / "journal.jsonl"
        if legacy.exists():
            path = legacy
        else:
            return []
    records = []
    for line in _read(path).split("\n"):
        if not line.strip():
            continue
        try:
            records.append(json.loads(line))
        except Exception:
            continue
    return records


def cmd_history(args):
    for rec in _target_scopes(args):
        set_scope(rec["id"])
        records = _read_journal(rec)
        if getattr(args, "all", False):
            print("== %s（%s）" % (rec["id"], rec["name"]))
        if not records:
            print("（暂无变更记录）")
            continue
        for r in records[-args.n :]:
            print(
                "%s  %-5s %-8s %-14s %s  %s"
                % (
                    r.get("ts", ""),
                    r.get("action", ""),
                    r.get("scope", ""),
                    r.get("file", ""),
                    r.get("id", ""),
                    r.get("title", ""),
                )
            )
        print("共 %d 次变更" % len(records))
    _CURRENT["scope"] = None
    return 0


def cmd_restore(args):
    name = resolve_file(args.file).name if not args.file.endswith(".md") else args.file
    base = history_dir()
    if not base.exists():
        raise SystemExit("没有历史快照目录 .kb_history/%s" % current_scope()["id"])
    candidates = sorted(d for d in base.iterdir() if d.is_dir() and (d / name).exists())
    if args.ts:
        candidates = [d for d in candidates if d.name == args.ts]
    if not candidates:
        raise SystemExit("找不到 %s 的历史快照" % name)
    source = candidates[-1]
    target = kb_dir() / name
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    _snapshot(target, stamp)
    shutil.copy2(source / name, target)
    _journal(
        {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "action": "restore",
            "file": name,
            "from": source.name,
            "after": _sha(_read(target)),
        }
    )
    print(
        "%s 已回滚 %s ← .kb_history/%s/%s"
        % (scope_tag(), name, current_scope()["id"], source.name)
    )
    return 0


def cmd_stats(args):
    scopes = _target_scopes(args)
    grand = 0
    for rec in scopes:
        set_scope(rec["id"])
        entries = all_entries()
        print("知识库：%s（%s）" % (rec["id"], kb_dir()))
        for p in kb_files():
            rows = [e for e in entries if e["file"] == p.name]
            placeholder = _read(p).count("（待补充）")
            print("  %-16s 条目 %2d  占位 %d" % (p.name, len(rows), placeholder))
        by_status = {}
        for e in entries:
            by_status[e["status"] or "未知"] = (
                by_status.get(e["status"] or "未知", 0) + 1
            )
        print(
            "合计 %d 条：%s"
            % (
                len(entries),
                "，".join("%s %d" % (k, v) for k, v in sorted(by_status.items())),
            )
        )
        grand += len(entries)
    if getattr(args, "all", False):
        print("全部知识库 %d 个，合计 %d 条" % (len(scopes), grand))
    _CURRENT["scope"] = None
    return 0


def render_tpl(text, ctx):
    def repl(match):
        key = match.group(1)
        return str(ctx.get(key, match.group(0)))

    return TPL_RE.sub(repl, text)


def render_index(scopes=None):
    """返回多库清单文本（只打印，不落文件）。"""
    scopes = scopes if scopes is not None else load_registry()
    lines = [
        "# 知识库清单",
        "",
        "> 由 `kb.py scopes` 输出；库列表保存在配置的 knowledge.scopes 段。",
        "",
        "| scope id | 名称 | 类型 | 父库 | 目录 | 条目数 |",
        "|---|---|---|---|---|---|",
    ]
    for rec in scopes:
        directory = scope_dir(rec)
        count = (
            sum(len(parse_entries(p)) for p in kb_files(rec))
            if directory.exists()
            else 0
        )
        lines.append(
            "| %s | %s | %s | %s | `%s` | %d |"
            % (
                rec["id"],
                rec["name"],
                rec["type"],
                rec.get("parent") or "-",
                rec["dir"],
                count,
            )
        )
    return "\n".join(lines) + "\n"


def cmd_scopes(args):
    scopes = load_registry()
    print("知识库根目录：%s" % kb_root())
    if not scopes:
        print("（尚未配置知识库，请先 kb.py init --id module-1 --name 模块1）")
        return 1 if getattr(args, "check", False) else 0
    print(
        "%-14s %-12s %-8s %-10s %-8s %s"
        % ("scope", "名称", "类型", "父库", "条目", "目录")
    )
    problems = 0
    seen = set()
    ids = {rec["id"] for rec in scopes}
    for rec in scopes:
        directory = scope_dir(rec)
        entries = (
            sum(len(parse_entries(p)) for p in kb_files(rec))
            if directory.exists()
            else 0
        )
        print(
            "%-14s %-12s %-8s %-10s %-8d %s"
            % (
                rec["id"],
                rec["name"],
                rec["type"],
                rec.get("parent") or "-",
                entries,
                rec["dir"],
            )
        )
        if rec["id"] in seen:
            print("  [问题] scope id 重复：%s" % rec["id"])
            problems += 1
        seen.add(rec["id"])
        if not directory.exists():
            print("  [问题] 目录不存在：%s" % directory)
            problems += 1
        elif not (directory / "00-索引.md").exists():
            print("  [问题] 缺少 00-索引.md：%s" % directory)
            problems += 1
        if rec.get("parent") and rec["parent"] not in ids:
            print("  [问题] 父库不存在：%s（%s）" % (rec["parent"], rec["id"]))
            problems += 1
    if getattr(args, "check", False) and problems:
        print("校验失败：%d 项问题" % problems)
        return 1
    print(
        "共 %d 个知识库%s"
        % (len(scopes), "，校验通过" if getattr(args, "check", False) else "")
    )
    return 0


def next_scope_id(scopes):
    """按 module-N 规则分配下一个可用的 scope id。"""
    used = {rec["id"] for rec in scopes}
    index = 1
    while "module-%d" % index in used:
        index += 1
    return "module-%d" % index


def init_scope(
    sid,
    name=None,
    scope_type="system",
    parent=None,
    directory=None,
    env=None,
    note="",
    force=False,
    with_cases=True,
):
    scopes = load_registry()
    sid = str(sid or "").strip() or next_scope_id(scopes)
    if not SCOPE_RE.match(sid):
        raise SystemExit(
            "scope id 只能用小写字母/数字/短横线，且以字母或数字开头：%s" % sid
        )
    if scope_type not in ("system", "module"):
        raise SystemExit("--type 只能是 system 或 module：%s" % scope_type)

    name = str(name or "").strip()
    if not name:
        matched = re.match(r"^module-(\d+)$", sid)
        name = ("模块%s" % matched.group(1)) if matched else sid

    folder = str(directory or name).strip()
    if folder in (".", "..", "") or any(sep in folder for sep in ("/", "\\")):
        raise SystemExit(
            "目录名不能为空、不能是 . 或 ..、不能含路径分隔符：%s" % folder
        )

    existing = next((rec for rec in scopes if rec["id"] == sid), None)
    if existing and not force:
        raise SystemExit("知识库已存在：%s（如需重建请加 --force）" % sid)
    if parent and not any(rec["id"] == parent for rec in scopes):
        raise SystemExit(
            "父库不存在：%s（可用：%s）" % (parent, ", ".join(r["id"] for r in scopes))
        )
    clash = next((rec for rec in scopes if rec["dir"] == folder), None)
    if clash and clash["id"] != sid and not force:
        raise SystemExit("目录已被知识库 %s 占用：%s" % (clash["id"], folder))

    target = scope_dir({"id": sid, "dir": folder})
    if target.exists() and any(target.glob("0*.md")) and not force:
        raise SystemExit("目标目录已有知识库文件：%s（如需覆盖请加 --force）" % target)

    if not TEMPLATE_KB_DIR.exists():
        raise SystemExit("缺少知识库模板目录：%s" % TEMPLATE_KB_DIR)

    cfg = load_config()
    parent_name = ""
    if parent:
        parent_rec = next((rec for rec in scopes if rec["id"] == parent), None)
        parent_name = parent_rec["name"] if parent_rec else ""
    ctx = {
        "SCOPE_ID": sid,
        "SCOPE_NAME": name,
        "SCOPE_TYPE": "系统" if scope_type == "system" else "模块",
        "PARENT_ID": parent or "-",
        "PARENT_NAME": parent_name or "-",
        "KB_ROOT": kb_root().name,
        "COMMON_PATH": (cfg.get("paths") or {}).get("common_lib", "WebTools/common"),
        "DEFAULT_ENV": cfg.get("default_env") or "uat",
        "TODAY": _today(),
    }

    created = []
    for src in sorted(p for p in TEMPLATE_KB_DIR.rglob("*") if p.is_file()):
        rel = src.relative_to(TEMPLATE_KB_DIR)
        dst = target / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        _write(dst, render_tpl(_read(src), ctx))
        created.append(rel.as_posix())

    record = {
        "id": sid,
        "name": name,
        "type": scope_type,
        "dir": folder,
        "parent": parent or None,
        "env": env or cfg.get("default_env"),
        "note": note or "",
    }
    scopes = [rec for rec in scopes if rec["id"] != sid]
    scopes.append(record)
    default_scope = knowledge_section().get("default_scope") or sid
    save_registry(scopes, default_scope=default_scope)

    print("已创建知识库：%s（%s）" % (record["id"], record["name"]))
    print("  类型：%s  父库：%s" % (record["type"], record.get("parent") or "-"))
    print("  目录：%s" % target)
    print("  文件：%s" % ", ".join(created))
    print("  配置：%s（knowledge.scopes）" % config_path())
    if default_scope == sid:
        print("  默认库：%s" % sid)

    try:
        try:
            from . import uimap as _uimap
        except ImportError:
            import uimap as _uimap

        _uimap.ensure_scope(record)
        print("  控件地图：%s" % _uimap.ui_map_dir(record))
    except Exception as exc:  # 控件地图联动失败不影响知识库创建
        print("  [警告] 页面控件地图创建失败：%s" % exc)
        print(
            "         可手动补建：python WebTools/common/uimap.py init --scope %s" % sid
        )

    try:
        try:
            from . import graphlib as _graphlib
        except ImportError:
            import graphlib as _graphlib

        directory, _created = _graphlib.ensure_for_scope(record)
        print("  测试资产图谱：%s" % directory)
    except Exception as exc:  # 图谱联动失败不影响知识库创建
        print("  [警告] 测试资产图谱创建失败：%s" % exc)
        print(
            "         可手动补建：python WebTools/common/graphlib.py init --scope %s"
            % sid
        )

    if with_cases:
        try:
            try:
                from . import caselib as _caselib
            except ImportError:
                import caselib as _caselib

            _caselib.new_module(
                folder,
                directory=folder,
                scope_id=sid,
                scope_type=scope_type,
                force=False,
            )
            print("  场景脚本库：%s" % (_caselib.case_root() / folder))
        except Exception as exc:  # 场景脚本库联动失败不影响知识库创建
            print("  [警告] 场景脚本库模块创建失败：%s" % exc)
            print(
                "         可手动补建：python WebTools/common/caselib.py new-module --name %s --scope %s"
                % (folder, sid)
            )
    return 0


def cmd_init(args):
    return init_scope(
        args.id,
        name=args.name,
        scope_type=args.type,
        parent=args.parent,
        directory=args.dir,
        env=args.env,
        note=args.note,
        force=args.force,
        with_cases=getattr(args, "with_cases", True),
    )


def _add_scope_option(parser, dest="scope"):
    parser.add_argument(
        "--scope",
        dest=dest,
        default=None,
        help="知识库 scope（id / 名称 / 目录），缺省用配置默认库",
    )


def build_parser():
    p = argparse.ArgumentParser(description="知识库结构化写入与体检工具（多库）")
    _add_scope_option(p, dest="scope_global")
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("add", help="新增条目")
    _add_scope_option(a)
    a.add_argument("--file", required=True)
    a.add_argument("--title", required=True)
    a.add_argument("--body", required=True)
    a.add_argument("--status", default="待验证")
    a.add_argument("--source", default="")
    a.add_argument("--evidence", default="")
    a.add_argument("--date", default="")
    a.add_argument("--tags", default="")
    a.add_argument("--log", action="store_true", help="同时写入 06-学习日志 变更流水")
    a.set_defaults(func=cmd_add)

    u = sub.add_parser("update", help="按 ID 修改条目")
    _add_scope_option(u)
    u.add_argument("--id", required=True)
    u.add_argument("--title")
    u.add_argument("--body")
    u.add_argument("--status")
    u.add_argument("--source")
    u.add_argument("--evidence")
    u.add_argument("--date")
    u.add_argument("--tags")
    u.add_argument("--log", action="store_true", help="同时写入 06-学习日志 变更流水")
    u.set_defaults(func=cmd_update)

    b = sub.add_parser("list", help="列出条目")
    _add_scope_option(b)
    b.add_argument("--file")
    b.add_argument("--status")
    b.add_argument("--all", action="store_true", help="遍历全部知识库")
    b.set_defaults(func=cmd_list)

    c = sub.add_parser("search", help="检索条目")
    _add_scope_option(c)
    c.add_argument("--keyword", required=True)
    c.add_argument("--all", action="store_true", help="遍历全部知识库")
    c.set_defaults(func=cmd_search)

    d = sub.add_parser("lint", help="体检")
    _add_scope_option(d)
    d.add_argument("--days", type=int, default=30)
    d.add_argument("--strict", action="store_true")
    d.add_argument("--all", action="store_true", help="遍历全部知识库")
    d.set_defaults(func=cmd_lint)

    e = sub.add_parser("stale", help="超期条目")
    _add_scope_option(e)
    e.add_argument("--days", type=int, default=30)
    e.add_argument("--all", action="store_true", help="遍历全部知识库")
    e.set_defaults(func=cmd_stale)

    f = sub.add_parser("history", help="变更流水")
    _add_scope_option(f)
    f.add_argument("--n", type=int, default=20)
    f.add_argument("--all", action="store_true", help="遍历全部知识库")
    f.set_defaults(func=cmd_history)

    g = sub.add_parser("restore", help="回滚文件")
    _add_scope_option(g)
    g.add_argument("--file", required=True)
    g.add_argument("--ts")
    g.set_defaults(func=cmd_restore)

    h = sub.add_parser("stats", help="覆盖度统计")
    _add_scope_option(h)
    h.add_argument("--all", action="store_true", help="遍历全部知识库")
    h.set_defaults(func=cmd_stats)

    i = sub.add_parser("init", help="新建知识库（系统/模块）")
    i.add_argument(
        "--id", help="scope id（小写字母/数字/短横线），缺省按 module-N 分配"
    )
    i.add_argument("--name", help="显示名称，同时作为子目录名；缺省 模块N")
    i.add_argument("--type", default="system", choices=("system", "module"))
    i.add_argument("--parent", help="父库 scope id（仅元数据，目录仍平级）")
    i.add_argument("--dir", help="子目录名，默认与 --name 相同")
    i.add_argument("--env", help="关联环境名（仅记录）")
    i.add_argument("--note", default="")
    i.add_argument("--force", action="store_true")
    i.add_argument(
        "--no-cases",
        dest="with_cases",
        action="store_false",
        help="不自动创建场景脚本库模块目录与场景清单",
    )
    i.set_defaults(func=cmd_init)

    j = sub.add_parser("scopes", help="列出/校验全部知识库")
    j.add_argument("--check", action="store_true", help="有问题则退出码 1")
    j.set_defaults(func=cmd_scopes)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    _parse_scope_arg(args)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
