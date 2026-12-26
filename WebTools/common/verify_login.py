# -*- coding: utf-8 -*-
"""登录自检：接口取 Cookie → 注入浏览器 → 打开业务首页。

用法：
    python WebTools/common/verify_login.py
    python WebTools/common/verify_login.py --domain <域名>
"""

import importlib
import sys
from pathlib import Path

COMMON_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(COMMON_DIR.parent))

pkg = importlib.import_module(COMMON_DIR.name)
config = importlib.import_module(COMMON_DIR.name + ".config")
auth = importlib.import_module(COMMON_DIR.name + ".auth")
discover = importlib.import_module(COMMON_DIR.name + ".login_discover")


def _base_url(domain, env_cfg):
    if domain:
        return "https://%s" % discover.normalize_domain(domain)
    return env_cfg.get("base_url")


def _expected_cookie(domain, env_cfg):
    target = discover.normalize_domain(domain or env_cfg.get("base_url"))
    profile = discover.load_profile(target) if target else None
    if profile and profile.get("primary_cookie"):
        return profile["primary_cookie"]
    return (env_cfg.get("cookie") or {}).get("name")


def main(argv=None):
    import argparse

    parser = argparse.ArgumentParser(description="登录自检：接口取 Cookie 后打开首页")
    parser.add_argument("--env")
    parser.add_argument("--role", default="default")
    parser.add_argument("--domain", help="业务域名，例如 <域名>")
    parser.add_argument("--headed", action="store_true")
    args = parser.parse_args(argv)

    env_name = args.env or config.default_env_name()
    env_cfg = config.get_env(env_name)
    domain = discover.normalize_domain(args.domain or env_cfg.get("base_url"))
    target_url = _base_url(domain, env_cfg)
    expected = _expected_cookie(domain, env_cfg)
    print(
        "[verify] 环境=%s 角色=%s 域名=%s 页面=%s"
        % (env_name, args.role, domain, target_url)
    )

    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        try:
            browser, context = auth.launch_logged_context(
                p,
                env=env_name,
                role=args.role,
                headless=False if args.headed else None,
                domain=domain,
            )
        except Exception as exc:
            print("[verify] FAILED: %s" % exc)
            return 1
        page = context.new_page()
        page.goto(target_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3000)

        titles = page.title()
        current = page.url
        names = [c["name"] for c in context.cookies()]
        print("[verify] title=%s" % titles)
        print("[verify] url=%s" % current)
        print("[verify] cookies=%s" % ", ".join(names))

        ok = True
        if expected and expected not in names:
            print("[verify] FAIL: 缺少 Cookie %s" % expected)
            ok = False
        if "login" in current.lower() or "signin" in current.lower():
            print("[verify] WARN: 当前 URL 疑似登录页，Cookie 可能无效或已过期")
            ok = False

        browser.close()

    print("[verify] %s" % ("OK" if ok else "FAILED"))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
