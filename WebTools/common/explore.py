# -*- coding: utf-8 -*-
"""页面探索：接口 Cookie 登录后一次性导出 菜单/链接/接口/表单字段/按钮。

用于学习模式摸底，产出的 JSON 是知识库条目的证据来源。
日志与产物统一落 <logs>/explore/<YYYYMMDD>/，不写入 result。

用法：
    python WebTools/common/explore.py --url https://example.com/xxx
    python WebTools/common/explore.py --url ... --headed --env uat --role default
"""

import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

try:
    from .config import get_path, load_config, project_root
except ImportError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from common.config import get_path, load_config, project_root

MENU_JS = """
() => {
  const pick = (nodes) => Array.from(nodes).map(a => ({
    text: (a.innerText || a.textContent || '').trim().replace(/\\s+/g, ' ').slice(0, 80),
    href: a.getAttribute('href') || '',
  })).filter(x => x.text);
  const navLinks = pick(document.querySelectorAll(
    'nav a, aside a, [class*=menu] a, [class*=nav] a, .el-menu a, .ant-menu a'));
  const allLinks = pick(document.querySelectorAll('a[href]'));
  return { navLinks, allLinks };
}
"""

FIELD_JS = """
() => {
  const labelOf = (el) => {
    if (el.id) {
      const l = document.querySelector(`label[for="${el.id}"]`);
      if (l) return (l.innerText || '').trim();
    }
    const wrap = el.closest('label, .el-form-item, .ant-form-item, .form-item');
    if (wrap) {
      const l = wrap.querySelector('label, .el-form-item__label, .ant-form-item-label');
      if (l) return (l.innerText || '').trim().slice(0, 60);
    }
    return '';
  };
  const fields = Array.from(document.querySelectorAll('input, select, textarea'))
    .filter(el => el.type !== 'hidden')
    .map(el => ({
      tag: el.tagName.toLowerCase(),
      type: el.type || '',
      name: el.getAttribute('name') || '',
      id: el.id || '',
      label: labelOf(el),
      placeholder: el.getAttribute('placeholder') || '',
      required: el.required || el.getAttribute('aria-required') === 'true',
      disabled: !!el.disabled,
      options: el.tagName === 'SELECT'
        ? Array.from(el.options).slice(0, 30).map(o => ({ value: o.value, text: (o.text || '').trim() }))
        : undefined,
    }));
  const buttons = Array.from(document.querySelectorAll('button, [role=button], a.btn'))
    .map(b => (b.innerText || b.textContent || '').trim().replace(/\\s+/g, ' '))
    .filter(t => t).slice(0, 100);
  return { fields, buttons };
}
"""


def _slug(url):
    path = urlparse(url).path.strip("/") or "index"
    slug = re.sub(r"[^0-9a-zA-Z\u4e00-\u9fa5]+", "_", path).strip("_")
    return (slug or "index")[:60]


def _is_api(response):
    try:
        ctype = (response.headers or {}).get("content-type", "")
    except Exception:
        ctype = ""
    if "json" in ctype:
        return True
    return response.request.resource_type in ("xhr", "fetch")


def explore(url, env=None, role="default", headless=True, wait_ms=8000):
    from playwright.sync_api import sync_playwright

    try:
        from . import auth
    except ImportError:
        from common import auth

    collected = []
    with sync_playwright() as p:
        browser, context = auth.launch_logged_context(
            p, env=env, role=role, headless=headless
        )
        page = context.new_page()

        def on_response(resp):
            try:
                if _is_api(resp):
                    collected.append(resp)
            except Exception:
                pass

        page.on("response", on_response)
        page.goto(url, wait_until="networkidle", timeout=90000)
        page.wait_for_timeout(wait_ms)
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(2000)

        title = page.title()
        current = page.url
        menus = page.evaluate(MENU_JS)
        form = page.evaluate(FIELD_JS)

        apis, seen = [], set()
        for resp in collected:
            try:
                key = (resp.request.method, resp.url)
                if key in seen:
                    continue
                seen.add(key)
                text = None
                try:
                    text = resp.text()
                except Exception:
                    pass
                parsed = urlparse(resp.url)
                apis.append(
                    {
                        "method": resp.request.method,
                        "url": resp.url,
                        "path": parsed.path,
                        "query": parsed.query,
                        "status": resp.status,
                        "content_type": (resp.headers or {}).get("content-type"),
                        "request_body": resp.request.post_data,
                        "response_preview": (
                            "\n".join(line[:400] for line in text.splitlines()[:8])
                            if text
                            else None
                        ),
                    }
                )
            except Exception:
                continue
        browser.close()

    out_dir = get_path("logs") / "explore" / datetime.now().strftime("%Y%m%d")
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / ("%s.json" % _slug(url))
    payload = {
        "target_url": url,
        "final_url": current,
        "title": title,
        "captured_at": datetime.now().isoformat(timespec="seconds"),
        "env": env or (load_config().get("default_env")),
        "role": role,
        "nav_links": menus.get("navLinks", []),
        "links_total": len(menus.get("allLinks", [])),
        "links": menus.get("allLinks", [])[:200],
        "fields": form.get("fields", []),
        "buttons": form.get("buttons", []),
        "api_total": len(apis),
        "apis": apis,
    }
    out.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2),
        encoding="utf-8",
        newline="\n",
    )
    print("[explore] 标题=%s" % title)
    print("[explore] 终址=%s" % current)
    print(
        "[explore] 菜单链接=%d 字段=%d 接口=%d"
        % (len(payload["nav_links"]), len(payload["fields"]), len(apis))
    )
    print("[explore] 输出=%s" % out.relative_to(project_root()))
    return str(out)


def build_parser():
    p = argparse.ArgumentParser(description="页面探索：菜单/接口/字段一次性导出")
    p.add_argument("--url", required=True)
    p.add_argument("--env")
    p.add_argument("--role", default="default")
    p.add_argument("--headed", action="store_true", help="有头模式（默认无头）")
    p.add_argument("--wait", type=int, default=8000)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    explore(
        args.url,
        env=args.env,
        role=args.role,
        headless=not args.headed,
        wait_ms=args.wait,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
