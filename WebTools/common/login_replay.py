# -*- coding: utf-8 -*-
"""纯接口重放登录：按 login_discover 产出的配方，用 requests 直接拿 Cookie。

日常登录都走这里，不开浏览器。配方缺失或重放失败时自动触发一次 login_discover。

用法：
    python WebTools/common/login_replay.py --domain <域名> --env uat
"""

import argparse
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import urljoin

import requests

try:
    from .accounts import get_account
    from .config import get_env, load_config
    from .login_discover import (
        load_profile,
        normalize_domain,
        profile_path,
    )
except ImportError:  # 允许单文件直接运行
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from common.accounts import get_account
    from common.config import get_env, load_config
    from common.login_discover import (
        load_profile,
        normalize_domain,
        profile_path,
    )

UA_CHROME = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)

FORM_RE = re.compile(r"<form\b[^>]*>", re.I)
ACTION_RE = re.compile(r"""action\s*=\s*["']([^"']*)["']""", re.I)


class _InputParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.inputs = []

    def handle_starttag(self, tag, attrs):
        if tag.lower() != "input":
            return
        data = {key.lower(): (value or "") for key, value in attrs}
        self.inputs.append(data)


def resolve_domain(domain=None, env=None):
    if domain:
        resolved = normalize_domain(domain)
        if resolved:
            return resolved
    env_cfg = get_env(env)
    base = env_cfg.get("base_url")
    resolved = normalize_domain(base)
    if not resolved:
        raise ValueError(
            "配置环境 %s 缺少 base_url，请显式传 domain" % (env or "default")
        )
    return resolved


def _parse_form(html, page_url):
    parser = _InputParser()
    try:
        parser.feed(html or "")
    except Exception:
        pass
    data = {}
    for item in parser.inputs:
        name = item.get("name")
        input_type = (item.get("type") or "text").lower()
        if not name or input_type in ("button", "file", "checkbox", "radio"):
            continue
        data[name] = item.get("value", "")
    action = page_url
    match = FORM_RE.search(html or "")
    if match:
        action_match = ACTION_RE.search(match.group(0))
        if action_match and action_match.group(1):
            action = urljoin(page_url, action_match.group(1))
    return data, action


def _pick_field(candidates, preferred, fallbacks):
    if preferred and preferred in candidates:
        return preferred
    for name in candidates:
        lowered = name.lower()
        if any(word in lowered for word in fallbacks):
            return name
    return preferred or fallbacks[0]


def _cookie_domain(cookie, profile):
    domain = getattr(cookie, "domain", "") or profile.get("cookie_domain") or ""
    if domain.startswith("."):
        return domain
    return domain or None


def _to_playwright_cookies(session, profile):
    cookies = []
    for cookie in session.cookies:
        name = getattr(cookie, "name", None)
        if not name:
            continue
        cookies.append(
            {
                "name": name,
                "value": getattr(cookie, "value", ""),
                "domain": _cookie_domain(cookie, profile),
                "path": getattr(cookie, "path", "/") or "/",
            }
        )
    for item in profile.get("extra_cookies") or []:
        if item and item.get("name"):
            cookies.append(
                {
                    "name": item["name"],
                    "value": str(item.get("value", "")),
                    "domain": item.get("domain") or profile.get("cookie_domain"),
                    "path": item.get("path", "/"),
                }
            )
    deduped = {}
    for item in cookies:
        if not item.get("domain"):
            continue
        key = (item["name"], item["domain"], item.get("path", "/"))
        deduped[key] = item
    return list(deduped.values())


def _replay(profile, env, role):
    username, password = get_account(env, role)
    session = requests.Session()
    session.trust_env = False

    headers = {
        "User-Agent": UA_CHROME,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }
    login_url = profile.get("sso_url") or profile.get("base_url")
    page = session.get(login_url, headers=headers, timeout=30)
    page.raise_for_status()

    form_data, page_action = _parse_form(page.text, page.url)
    user_field = _pick_field(
        form_data,
        profile.get("user_field"),
        ("user", "account", "login", "email", "工号"),
    )
    pass_field = _pick_field(
        form_data,
        profile.get("pass_field"),
        ("pass", "pwd", "密码"),
    )

    payload = dict(form_data)
    for key, value in (profile.get("hidden_values") or {}).items():
        if key in (user_field, pass_field, profile.get("submit_field")):
            continue
        if not payload.get(key):
            payload[key] = value
    payload[user_field] = username
    payload[pass_field] = password
    submit_field = profile.get("submit_field")
    if submit_field and submit_field not in payload:
        payload[submit_field] = profile.get("submit_value", "submit")

    action = page_action or profile.get("action") or login_url
    method = (profile.get("method") or "POST").upper()

    if method == "GET":
        response = session.get(action, params=payload, headers=headers, timeout=30)
    else:
        response = session.post(
            action,
            data=payload,
            headers={
                "User-Agent": UA_CHROME,
                "Content-Type": "application/x-www-form-urlencoded",
                "Referer": page.url,
            },
            timeout=30,
            allow_redirects=True,
        )
    response.raise_for_status()

    primary = profile.get("primary_cookie")
    names = {item.name for item in session.cookies}
    if primary and primary not in names:
        try:
            session.get(
                profile.get("base_url") or login_url,
                headers=headers,
                timeout=30,
                allow_redirects=True,
            )
        except Exception:
            pass
        names = {item.name for item in session.cookies}

    if primary and primary not in names:
        raise RuntimeError("重放后未获取到主 Cookie %s" % primary)
    if not session.cookies:
        raise RuntimeError("重放后未获取到任何 Cookie")
    return _to_playwright_cookies(session, profile)


def _discover(domain, env, role):
    try:
        from . import login_discover
    except ImportError:
        from common import login_discover
    return login_discover.discover(domain=domain, env=env, role=role)


def get_cookies(domain=None, env=None, role="default", force_discover=False):
    """按域名取 Cookie：优先纯接口重放，配方缺失/失败时发现一次再重放。"""
    resolved = resolve_domain(domain, env)
    env_name = env or load_config().get("default_env")

    profile = None if force_discover else load_profile(resolved)
    if not profile:
        print("[replay] 未找到登录配方，先抓取一次：%s" % resolved)
        profile = _discover(resolved, env_name, role)
        return _replay(profile, env_name, role)

    try:
        return _replay(profile, env_name, role)
    except Exception as exc:
        print("[replay] 重放失败（%s），重新抓取登录配方后重试" % exc)
        profile = _discover(resolved, env_name, role)
        return _replay(profile, env_name, role)


def clear_profile(domain=None, env=None):
    resolved = resolve_domain(domain, env)
    path = profile_path(resolved)
    if path.exists():
        path.unlink()
    return path


def build_parser():
    parser = argparse.ArgumentParser(description="纯接口重放登录，输出 Cookie")
    parser.add_argument("--domain", help="业务域名，例如 <域名>")
    parser.add_argument("--env", help="环境名（用于读账号）")
    parser.add_argument("--role", default="default")
    parser.add_argument(
        "--force-discover", action="store_true", help="忽略缓存配方，重新抓取"
    )
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        cookies = get_cookies(
            domain=args.domain,
            env=args.env,
            role=args.role,
            force_discover=args.force_discover,
        )
    except Exception as exc:
        print("[replay] FAILED: %s" % exc)
        return 1
    print("[replay] Cookie 数=%d" % len(cookies))
    for item in cookies:
        value = str(item.get("value") or "")
        masked = value[:4] + "***" + value[-4:] if len(value) > 12 else "***"
        print(
            "  - %s=%s domain=%s path=%s"
            % (item["name"], masked, item.get("domain"), item.get("path"))
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
