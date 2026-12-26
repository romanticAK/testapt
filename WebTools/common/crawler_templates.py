# -*- coding: utf-8 -*-
"""爬虫模板：页面接口全量抓取（模式⑥）。

用法：
    from crawler_templates import capture_page_apis
    capture_page_apis("https://目标页面地址")
"""

import importlib
import json
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

ROOT_MARK = "WebTools/common/test-digital-human.config.yaml"
COMMON_PATH = "WebTools/common"


def _project_root():
    p = Path(__file__).resolve()
    for parent in [p, *p.parents]:
        if (parent / ROOT_MARK).exists():
            return parent
    return Path.cwd()


def _load_auth():
    root = _project_root()
    common = root / COMMON_PATH
    if str(common.parent) not in sys.path:
        sys.path.insert(0, str(common.parent))
    return importlib.import_module(common.name + ".auth")


def _is_api(response):
    try:
        ctype = (response.headers or {}).get("content-type", "")
    except Exception:
        ctype = ""
    if "json" in ctype:
        return True
    req = response.request
    return req.resource_type in ("xhr", "fetch")


def capture_page_apis(url, env=None, role="default", output_dir=None, wait_ms=10000):
    """无头打开页面，抓取全部接口请求，输出 JSON 清单。"""
    from playwright.sync_api import sync_playwright

    auth = _load_auth()
    collected = []

    with sync_playwright() as p:
        browser, context = auth.launch_logged_context(
            p, env=env, role=role, headless=True
        )
        page = context.new_page()

        def on_response(resp):
            try:
                if not _is_api(resp):
                    return
                req = resp.request
                body = None
                try:
                    body = req.post_data
                    if body:
                        body = json.loads(body)
                except Exception:
                    pass
                collected.append((resp, req, body))
            except Exception:
                pass

        page.on("response", on_response)
        page.goto(url, wait_until="networkidle", timeout=90000)
        page.wait_for_timeout(wait_ms)
        page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
        page.wait_for_timeout(3000)

        apis = []
        seen = set()
        for resp, req, body in collected:
            try:
                key = (req.method, resp.url)
                if key in seen:
                    continue
                seen.add(key)
                try:
                    text = resp.text()
                except Exception:
                    text = None
                preview = None
                if text:
                    preview = "\n".join(line[:500] for line in text.splitlines()[:10])
                parsed = urlparse(resp.url)
                apis.append(
                    {
                        "method": req.method,
                        "url": resp.url,
                        "params": dict(
                            (k, v)
                            for k, v in (
                                pair.split("=", 1)
                                for pair in (parsed.query or "").split("&")
                                if "=" in pair
                            )
                        ),
                        "request_body": body,
                        "status": resp.status,
                        "content_type": (resp.headers or {}).get("content-type"),
                        "response_preview": preview,
                    }
                )
            except Exception:
                continue

        browser.close()

    root = _project_root()
    out_dir = Path(output_dir) if output_dir else root / "Log" / "output"
    out_dir.mkdir(parents=True, exist_ok=True)
    domain = urlparse(url).netloc.replace(":", "_") or "page"
    out = out_dir / (
        "接口清单_%s_%s.json" % (domain, datetime.now().strftime("%Y%m%d"))
    )
    payload = {
        "target_url": url,
        "captured_at": datetime.now().isoformat(timespec="seconds"),
        "total": len(apis),
        "apis": apis,
    }
    with open(out, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    print("[capture] 接口数=%d 输出=%s" % (len(apis), out))
    return str(out)
