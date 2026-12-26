# -*- coding: utf-8 -*-
"""会话收尾自检：确认本次学习/执行是否已沉淀（支持多知识库）。

检查项：
1. 今天是否通过 kb.py 在该知识库写入过知识（变更流水）；
2. 知识库体检是否有硬问题（重复标题/缺元数据/断链/编码）；
3. 各文件占位与条目覆盖度。

用法：
    python WebTools/common/selfcheck.py              # 只报告默认库
    python WebTools/common/selfcheck.py --scope demo  # 指定知识库
    python WebTools/common/selfcheck.py --all        # 遍历全部知识库
    python WebTools/common/selfcheck.py --strict     # 今日零沉淀则退出码 1
"""

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

try:
    from . import kb
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from common import kb


def _today_records(rec=None):
    path = kb.journal_path(rec)
    if not path.exists():
        legacy = kb.root() / ".kb_history" / "journal.jsonl"
        if rec is None and legacy.exists():
            path = legacy
        else:
            return []
    today = datetime.now().strftime("%Y-%m-%d")
    rows = []
    for line in kb._read(path).split("\n"):
        if not line.strip():
            continue
        try:
            record = json.loads(line)
        except Exception:
            continue
        if str(record.get("ts", "")).startswith(today) and record.get("action") in (
            "add",
            "update",
        ):
            rows.append(record)
    return rows


def _check_one(rec):
    kb.set_scope(rec["id"])
    ok = True
    rows = _today_records(rec)
    print("== 今日沉淀（%s / %s）==" % (rec["id"], rec["name"]))
    if rows:
        for r in rows:
            print(
                "  + %s %s  %s"
                % (r.get("id", ""), r.get("file", ""), r.get("title", ""))
            )
    else:
        print("  今日无新增知识条目")
        ok = False

    entries = kb.all_entries()
    print("== 知识库概况 ==")
    for p in kb.kb_files():
        n = len([e for e in entries if e["file"] == p.name])
        placeholder = kb._read(p).count("（待补充）")
        print("  %-16s 条目 %2d  占位 %d" % (p.name, n, placeholder))

    print("== 体检 ==")
    lint_code = kb.cmd_lint(argparse.Namespace(days=30, strict=False))
    if lint_code:
        ok = False

    print("== 测试资产（ui-map / testassets）==")
    try:
        try:
            from . import graphlib as _graphlib
            from . import uimap as _uimap
        except ImportError:
            import graphlib as _graphlib
            import uimap as _uimap
    except Exception as exc:
        print("  [警告] 资产工具导入失败：%s" % exc)
        return ok
    try:
        e, w, st = _uimap.validate_scope(rec, days=30)
        print(
            "  ui-map：页面 %d / 控件 %d / 已核 %d / 草稿 %d / 过期 %d"
            % (
                st["pages"],
                st["controls"],
                st["verified"],
                st["draft"],
                st["stale"],
            )
        )
        for x in e[:10]:
            print("  [ui-map 错误] %s" % x)
        if e:
            ok = False
    except Exception as exc:
        print("  [警告] ui-map 校验失败：%s" % exc)
    module = str(rec.get("dir") or rec.get("id"))
    if _graphlib.module_dir(module).exists():
        try:
            ge, gw, gs = _graphlib.validate_module(module, days=30)
            print(
                "  testassets：功能 %d / 页面 %d / 入口 %d / 流程 %d / 影响 %d"
                % (
                    gs["features"],
                    gs["pages"],
                    gs["entries"],
                    gs["flows"],
                    gs["impacts"],
                )
            )
            for x in ge[:10]:
                print("  [图谱错误] %s" % x)
            if ge:
                ok = False
        except Exception as exc:
            print("  [警告] 图谱校验失败：%s" % exc)
    else:
        print(
            "  testassets：未初始化（可执行 graphlib.py init --scope %s）" % rec["id"]
        )
    return ok


def main(argv=None):
    parser = argparse.ArgumentParser(description="知识沉淀收尾自检（多知识库）")
    parser.add_argument("--strict", action="store_true")
    parser.add_argument("--scope", default=None, help="知识库 scope（默认配置默认库）")
    parser.add_argument("--all", action="store_true", help="遍历全部知识库")
    args = parser.parse_args(argv)

    try:
        kb.set_scope(args.scope)
        scopes = kb.load_registry() if args.all else [kb.current_scope()]
    except SystemExit as exc:
        print(str(exc))
        return 2

    results = []
    for rec in scopes:
        results.append((rec, _check_one(rec)))

    print("== 结论 ==")
    if all(ok for _, ok in results):
        print("  通过：本次已有沉淀且无硬问题")
        return 0
    for rec, ok in results:
        if not ok:
            print("  [未通过] %s（%s）" % (rec["id"], rec["name"]))
    print("  未通过：请先调用 kb.py add 回写本次新知识，或修复体检问题")
    return 1 if args.strict else 0


if __name__ == "__main__":
    sys.exit(main())
