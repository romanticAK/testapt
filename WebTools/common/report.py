# -*- coding: utf-8 -*-
"""HTML 报告生成：学习报告 / 测试报告（单文件，截图 base64 内嵌）。

用法：
    python WebTools/common/report.py --spec Log/report_spec.json
    python WebTools/common/report.py --spec spec.json --no-auto-kb --out-dir result

spec 结构：
{
  "kind": "learn",                     # learn=学习报告 / test=测试报告
  "title": "审批流学习",
  "env": "uat",
  "summary": "一句话结论",
  "cards": [{"label": "学习功能", "value": "3"}],
  "sections": [
    {
      "title": "学习范围",
      "paragraphs": ["自然段"],
      "kv": {"页面": "审批列表", "场景": "提交审批"},
      "table": {"headers": ["功能", "页面", "结果"], "rows": [["A", "/a", "通过"]]},
      "shots": [{"path": "Log/screenshots/a.png", "caption": "首页截图"}],
      "items": ["要点一", "要点二"],
      "notes": ["待验证：..."],
      "code": "python x.py"
    }
  ]
}
"""

import argparse
import base64
import html
import json
import sys
from datetime import datetime
from pathlib import Path

try:
    from . import kb
    from .config import get_path, load_config
except ImportError:  # pragma: no cover
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from common import kb
    from common.config import get_path, load_config

KIND_LABEL = {"learn": "学习报告", "test": "测试报告"}
BADGES = {
    "通过": "pass",
    "成功": "pass",
    "达成": "pass",
    "失败": "fail",
    "不通过": "fail",
    "阻塞": "block",
    "跳过": "skip",
    "待验证": "warn",
    "待确认": "warn",
    "部分通过": "warn",
}

CSS = """
:root{--fg:#1f2430;--muted:#6b7280;--line:#e5e7eb;--bg:#f7f8fa;--card:#fff;
--primary:#2563eb;--pass:#15803d;--pass-bg:#dcfce7;--fail:#b91c1c;--fail-bg:#fee2e2;
--warn:#b45309;--warn-bg:#fef3c7;--block:#6b21a8;--block-bg:#f3e8ff;--skip:#4b5563;--skip-bg:#e5e7eb}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--fg);
font:14px/1.7 -apple-system,"Segoe UI","Microsoft YaHei",sans-serif}
.wrap{max-width:1040px;margin:0 auto;padding:28px 20px 60px}
header.page{background:linear-gradient(135deg,#2563eb,#1e40af);color:#fff;border-radius:14px;
padding:24px 28px;box-shadow:0 8px 24px rgba(30,64,175,.18)}
header.page .kind{display:inline-block;font-size:12px;letter-spacing:2px;
background:rgba(255,255,255,.18);padding:3px 10px;border-radius:999px}
header.page h1{margin:10px 0 6px;font-size:26px;line-height:1.35}
header.page .meta{font-size:13px;opacity:.9}
header.page .meta span{margin-right:16px}
.summary{margin:18px 0 0;background:var(--card);border:1px solid var(--line);
border-left:4px solid var(--primary);border-radius:10px;padding:14px 18px}
.cards{display:flex;flex-wrap:wrap;gap:14px;margin:18px 0 0}
.card{flex:1 1 150px;background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:14px 16px}
.card .value{font-size:24px;font-weight:700;color:var(--primary)}
.card .label{font-size:12px;color:var(--muted);margin-top:2px}
section.sec{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:20px 22px;margin-top:18px}
section.sec h2{margin:0 0 14px;font-size:17px;padding-left:10px;border-left:4px solid var(--primary)}
section.sec h2 .idx{color:var(--muted);font-weight:400;margin-right:6px}
p{margin:8px 0}
table{width:100%;border-collapse:collapse;margin:10px 0;font-size:13px}
th,td{border:1px solid var(--line);padding:8px 10px;text-align:left;vertical-align:top}
th{background:#f3f4f6;font-weight:600;white-space:nowrap}
tbody tr:nth-child(even){background:#fbfbfd}
dl.kv{display:grid;grid-template-columns:130px 1fr;gap:6px 12px;margin:8px 0}
dl.kv dt{color:var(--muted)}
dl.kv dd{margin:0}
ul{margin:8px 0;padding-left:22px}
li{margin:4px 0}
.badge{display:inline-block;padding:1px 9px;border-radius:999px;font-size:12px;font-weight:600}
.badge.pass{color:var(--pass);background:var(--pass-bg)}
.badge.fail{color:var(--fail);background:var(--fail-bg)}
.badge.warn{color:var(--warn);background:var(--warn-bg)}
.badge.block{color:var(--block);background:var(--block-bg)}
.badge.skip{color:var(--skip);background:var(--skip-bg)}
figure.shot{margin:14px 0}
figure.shot img{width:100%;border:1px solid var(--line);border-radius:8px;display:block}
figure.shot figcaption{font-size:12px;color:var(--muted);margin-top:6px;text-align:center}
.note{background:var(--warn-bg);border-left:4px solid var(--warn);border-radius:8px;
padding:10px 14px;margin:10px 0;font-size:13px}
pre{background:#0f172a;color:#e2e8f0;padding:14px 16px;border-radius:8px;overflow:auto;
font-size:12.5px;line-height:1.6}
.missing{color:var(--fail);background:var(--fail-bg);border-radius:8px;padding:8px 12px;font-size:13px}
footer{margin-top:26px;text-align:center;color:var(--muted);font-size:12px}
@media print{body{background:#fff}.wrap{padding:0}header.page{box-shadow:none}
section.sec,header.page{break-inside:avoid}}
"""


def _esc(value):
    return html.escape("" if value is None else str(value))


def _data_uri(path):
    p = Path(path)
    if not p.is_absolute():
        p = _root() / p
    if not p.exists():
        return None
    suffix = p.suffix.lower()
    mime = {
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".gif": "image/gif",
        ".webp": "image/webp",
    }.get(suffix, "image/png")
    encoded = base64.b64encode(p.read_bytes()).decode("ascii")
    return "data:%s;base64,%s" % (mime, encoded)


def _root():
    try:
        return get_path("result").parent
    except Exception:  # pragma: no cover
        return Path.cwd()


def _cell(value):
    text = "" if value is None else str(value)
    key = BADGES.get(text.strip())
    if key:
        return '<span class="badge %s">%s</span>' % (key, _esc(text))
    return _esc(text)


class Report:
    """按章节累积内容，最后渲染为单文件 HTML。"""

    def __init__(
        self, kind="test", title="", env=None, summary="", cards=None, system=None
    ):
        self.kind = kind if kind in KIND_LABEL else "test"
        self.title = title or KIND_LABEL[self.kind]
        self.summary = summary
        self.cards = list(cards or [])
        self.sections = []
        self.config = self._safe_config()
        self.env = env or (self.config.get("default_env") if self.config else None)
        self.system = system or (
            (self.config.get("system") or {}).get("name") if self.config else None
        )
        self.base_url = self._env_url(self.env)

    def _safe_config(self):
        try:
            return load_config() or {}
        except Exception:  # pragma: no cover
            return {}

    def _env_url(self, env_name):
        envs = (self.config or {}).get("envs") or {}
        return ((envs.get(env_name) or {}).get("base_url")) if env_name else None

    def add_section(
        self,
        title,
        paragraphs=None,
        kv=None,
        table=None,
        shots=None,
        items=None,
        notes=None,
        code=None,
    ):
        self.sections.append(
            {
                "title": title,
                "paragraphs": [p for p in (paragraphs or []) if p],
                "kv": dict(kv or {}),
                "table": table or None,
                "shots": list(shots or []),
                "items": list(items or []),
                "notes": [n for n in (notes or []) if n],
                "code": code,
            }
        )
        return self

    def auto_kb(self, since=None):
        """把 since（默认今天）写入知识库的条目汇总成一节。"""
        since = since or datetime.now().strftime("%Y-%m-%d")
        records = self._journal_records(since)
        if not records:
            self.add_section(
                "本次沉淀知识",
                notes=["本次未通过 kb.py 写入新知识条目，请确认是否遗漏沉淀。"],
            )
            return self

        try:
            index = {e["id"]: e for e in kb.all_entries()}
        except Exception:  # pragma: no cover
            index = {}

        rows = []
        for rec in records:
            entry = index.get(rec.get("id"), {})
            body = " ".join((entry.get("body") or "").split())
            if len(body) > 90:
                body = body[:90] + "…"
            rows.append(
                [
                    rec.get("id", ""),
                    rec.get("file", ""),
                    rec.get("title", ""),
                    rec.get("status", ""),
                    rec.get("source", ""),
                    body,
                ]
            )
        self.add_section(
            "本次沉淀知识",
            paragraphs=["以下条目由 kb.py 于 %s 起写入或更新。" % since],
            table={
                "headers": ["条目", "文件", "标题", "状态", "来源", "摘要"],
                "rows": rows,
            },
        )
        return self

    def _journal_records(self, since):
        try:
            path = kb.journal_path()
        except Exception:  # pragma: no cover
            return []
        if not path.exists():
            return []
        out = []
        for line in path.read_text(encoding="utf-8-sig").split("\n"):
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if rec.get("action") not in ("add", "update"):
                continue
            if str(rec.get("ts", ""))[:10] >= since:
                out.append(rec)
        return out

    def render(self):
        parts = [
            "<!DOCTYPE html>",
            '<html lang="zh-CN"><head><meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            "<title>%s</title>" % _esc(self.title),
            "<style>%s</style>" % CSS,
            '</head><body><div class="wrap">',
            self._header(),
            self._summary(),
            self._cards(),
        ]
        for idx, sec in enumerate(self.sections, 1):
            parts.append(self._section(idx, sec))
        parts.append(
            "<footer>由 test-digital-human 自动生成 · %s</footer>" % _esc(self._now())
        )
        parts.append("</div></body></html>")
        return "\n".join(parts)

    def save(self, out_dir=None, name=None):
        target_dir = Path(out_dir) if out_dir else get_path("result", "result")
        target_dir.mkdir(parents=True, exist_ok=True)
        code = ((self.config.get("system") or {}).get("code")) or "report"
        filename = name or "%s_%s_%s.html" % (
            KIND_LABEL[self.kind],
            code,
            datetime.now().strftime("%Y%m%d_%H%M%S"),
        )
        path = target_dir / filename
        path.write_text(self.render(), encoding="utf-8")
        return path

    def _now(self):
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def _header(self):
        meta = []
        if self.system:
            meta.append("系统：%s" % _esc(self.system))
        if self.env:
            meta.append("环境：%s" % _esc(self.env))
        if self.base_url:
            meta.append("地址：%s" % _esc(self.base_url))
        meta.append("生成时间：%s" % _esc(self._now()))
        return (
            '<header class="page"><span class="kind">%s</span><h1>%s</h1>'
            '<div class="meta">%s</div></header>'
            % (
                _esc(KIND_LABEL[self.kind]),
                _esc(self.title),
                "".join("<span>%s</span>" % m for m in meta),
            )
        )

    def _summary(self):
        if not self.summary:
            return ""
        return '<div class="summary">%s</div>' % _esc(self.summary)

    def _cards(self):
        if not self.cards:
            return ""
        items = []
        for card in self.cards:
            items.append(
                '<div class="card"><div class="value">%s</div>'
                '<div class="label">%s</div></div>'
                % (_esc(card.get("value", "")), _esc(card.get("label", "")))
            )
        return '<div class="cards">%s</div>' % "".join(items)

    def _section(self, idx, sec):
        body = []
        for text in sec["paragraphs"]:
            body.append("<p>%s</p>" % _esc(text))
        if sec["kv"]:
            rows = "".join(
                "<dt>%s</dt><dd>%s</dd>" % (_esc(k), _esc(v))
                for k, v in sec["kv"].items()
            )
            body.append('<dl class="kv">%s</dl>' % rows)
        if sec["items"]:
            body.append(
                "<ul>%s</ul>" % "".join("<li>%s</li>" % _esc(i) for i in sec["items"])
            )
        table = sec["table"]
        if table and table.get("headers"):
            head = "".join("<th>%s</th>" % _esc(h) for h in table["headers"])
            rows = []
            for row in table.get("rows") or []:
                cells = "".join("<td>%s</td>" % _cell(c) for c in row)
                rows.append("<tr>%s</tr>" % cells)
            body.append(
                "<table><thead><tr>%s</tr></thead><tbody>%s</tbody></table>"
                % (head, "".join(rows))
            )
        for shot in sec["shots"]:
            body.append(self._figure(shot))
        for note in sec["notes"]:
            body.append('<div class="note">%s</div>' % _esc(note))
        if sec["code"]:
            body.append("<pre>%s</pre>" % _esc(sec["code"]))
        return (
            '<section class="sec"><h2><span class="idx">%02d</span>%s</h2>%s</section>'
            % (idx, _esc(sec["title"]), "".join(body))
        )

    def _figure(self, shot):
        path = shot.get("path") if isinstance(shot, dict) else shot
        caption = shot.get("caption", "") if isinstance(shot, dict) else ""
        uri = _data_uri(path) if path else None
        if not uri:
            return '<div class="missing">截图缺失：%s</div>' % _esc(path)
        cap = "<figcaption>%s</figcaption>" % _esc(caption) if caption else ""
        return '<figure class="shot"><img src="%s" alt="%s">%s</figure>' % (
            uri,
            _esc(caption),
            cap,
        )


def build(kind="test", title="", env=None, summary="", cards=None):
    return Report(kind=kind, title=title, env=env, summary=summary, cards=cards)


def from_spec(spec):
    report = Report(
        kind=spec.get("kind", "test"),
        title=spec.get("title", ""),
        env=spec.get("env"),
        summary=spec.get("summary", ""),
        cards=spec.get("cards"),
        system=spec.get("system"),
    )
    for sec in spec.get("sections") or []:
        report.add_section(
            title=sec.get("title", "未命名章节"),
            paragraphs=sec.get("paragraphs"),
            kv=sec.get("kv"),
            table=sec.get("table"),
            shots=sec.get("shots"),
            items=sec.get("items"),
            notes=sec.get("notes"),
            code=sec.get("code"),
        )
    return report


def _load_spec(path):
    """读 spec，兼容 UTF-8（含 BOM）、GBK 与 PowerShell 5.1 的默认 ANSI 写法。"""
    raw = path.read_bytes()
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


def main(argv=None):
    parser = argparse.ArgumentParser(description="生成 HTML 学习/测试报告")
    parser.add_argument("--spec", required=True, help="报告 JSON 描述文件")
    parser.add_argument("--out-dir", default=None, help="输出目录（默认 paths.result）")
    parser.add_argument("--name", default=None, help="自定义文件名")
    parser.add_argument("--since", default=None, help="知识汇总起始日期 YYYY-MM-DD")
    parser.add_argument(
        "--no-auto-kb", action="store_true", help="不自动汇总当日知识条目"
    )
    parser.add_argument("--auto-kb", action="store_true", help="强制汇总知识条目")
    parser.add_argument(
        "--scope", default=None, help="知识库 scope（默认取配置默认库）"
    )
    args = parser.parse_args(argv)

    try:
        kb.set_scope(args.scope)
        kb.current_scope()
    except SystemExit:
        print("知识库 scope 无效：%s" % args.scope)
        return 2

    spec_path = Path(args.spec)
    if not spec_path.exists():
        print("找不到 spec 文件：%s" % spec_path)
        return 2
    spec = _load_spec(spec_path)

    report = from_spec(spec)
    want_kb = args.auto_kb or (report.kind == "learn" and not args.no_auto_kb)
    if want_kb:
        report.auto_kb(args.since)

    path = report.save(args.out_dir, args.name)
    print("报告已生成：%s" % path)
    print(
        "章节数：%d  截图数：%d"
        % (
            len(report.sections),
            sum(len(s["shots"]) for s in report.sections),
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
