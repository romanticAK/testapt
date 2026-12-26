# -*- coding: utf-8 -*-
"""登录发现：无头浏览器实际走一次登录，抓出可纯接口重放的登录配方。

只在首次登录、或 SSO 改版导致重放失败时运行；日常登录不开浏览器。
产出 <logs>/login_profile/<domain>.json，供 login_replay.py 重放。

用法：
    python WebTools/common/login_discover.py --domain <域名> --env uat
    python WebTools/common/login_discover.py --url https://<域名> --headed
"""

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import urljoin, urlparse

try:
    from .accounts import get_account
    from .config import browser_option, get_env, get_path, load_config, project_root
except ImportError:  # 允许单文件直接运行
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from common.accounts import get_account
    from common.config import (
        browser_option,
        get_env,
        get_path,
        load_config,
        project_root,
    )

UA_CHROME = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)

LOGIN_HINTS = (
    "login",
    "signin",
    "sign-in",
    "sign_on",
    "sso",
    "auth",
    "cas",
    "passport",
)
CAPTCHA_HINTS = (
    "验证码",
    "captcha",
    "动态码",
    "短信验证",
    "二次认证",
    "mfa",
    "otp",
    "扫码登录",
    "统一身份认证",
)

FORM_JS = """
() => {
  const visible = (el) => !!(el.offsetWidth || el.offsetHeight || el.getClientRects().length);
  const inputs = Array.from(document.querySelectorAll('input, button'))
    .map((el) => ({
      tag: el.tagName.toLowerCase(),
      type: (el.getAttribute('type') || '').toLowerCase(),
      name: el.getAttribute('name') || '',
      id: el.id || '',
      placeholder: el.getAttribute('placeholder') || '',
      value: el.getAttribute('value') || el.value || '',
      text: (el.innerText || el.value || '').trim().slice(0, 40),
      visible: visible(el),
    }));
  const form = document.querySelector('form');
  return {
    inputs,
    action: form ? form.action : '',
    method: form ? (form.method || 'get').toLowerCase() : '',
    title: document.title,
  };
}
"""


class ManualRequired(Exception):
    """需要人工完成验证码 / MFA。"""


def normalize_domain(value):
    """把域名或 URL 统一成 host。"""
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    if "://" not in text:
        text = "https://" + text
    host = urlparse(text).netloc.split("@")[-1]
    return host.split(":")[0].lower() or None


def base_url_of(domain):
    return "https://%s" % domain


def profile_dir():
    cfg = load_config()
    rel = (cfg.get("login") or {}).get("profile_dir") or "Log/login_profile"
    path = Path(rel)
    return path if path.is_absolute() else project_root() / path


def profile_path(domain):
    return profile_dir() / ("%s.json" % domain)


def load_profile(domain):
    path = profile_path(domain)
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def save_profile(profile):
    path = profile_path(profile["domain"])
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(profile, ensure_ascii=False, indent=2),
        encoding="utf-8",
        newline="\n",
    )
    return path


def _is_login_url(url):
    text = (url or "").lower()
    return any(hint in text for hint in LOGIN_HINTS)


def _resolve_login_page_url(url):
    """把重定向后的 URL 还原成真正的登录页地址（去掉 service 回跳参数干扰）。"""
    return url or ""


def _visible_inputs(form_info):
    return [
        item
        for item in form_info.get("inputs") or []
        if item.get("visible")
        and item.get("type") not in ("hidden", "submit", "button")
    ]


def _score_username(item):
    key = " ".join(
        [
            str(item.get("name") or ""),
            str(item.get("id") or ""),
            str(item.get("placeholder") or ""),
        ]
    ).lower()
    score = 0
    for word in ("user", "account", "login", "email", "工号", "账号", "帐号", "用户名"):
        if word in key:
            score += 3
    if item.get("type") in ("text", "email", "tel"):
        score += 2
    return score


def _pick_fields(form_info):
    inputs = _visible_inputs(form_info)
    password = next((item for item in inputs if item.get("type") == "password"), None)
    candidates = [item for item in inputs if item is not password]
    username = max(candidates, key=_score_username) if candidates else None
    return username, password


def _selector(item):
    if item.get("name"):
        return 'input[name="%s"]' % item["name"]
    if item.get("id"):
        return "#%s" % item["id"]
    return ""


def _find_login_frame(page):
    for frame in page.frames:
        try:
            locator = frame.locator("input[type=password]:visible")
            if locator.count():
                return frame
        except Exception:
            continue
    return None


def _fill_login(frame, username_field, password_field, username, password):
    user_sel = _selector(username_field)
    pass_sel = _selector(password_field)
    if not pass_sel:
        raise RuntimeError("未定位到密码输入框")
    if user_sel:
        frame.locator(user_sel).first.fill(username)
    frame.locator(pass_sel).first.fill(password)


def _submit(frame):
    try:
        frame.locator(pass_sel_of(frame)).first.press("Enter")
        return
    except Exception:
        pass
    for selector in (
        'button[type="submit"]',
        'input[type="submit"]',
        'button:has-text("登录")',
        'button:has-text("登 录")',
        'button:has-text("Sign in")',
        'button:has-text("确定")',
        'button:has-text("下一步")',
    ):
        try:
            locator = frame.locator(selector)
            if locator.count() and locator.first.is_visible():
                locator.first.click()
                return
        except Exception:
            continue
    raise RuntimeError("未找到登录提交按钮")


def pass_sel_of(frame):
    return "input[type=password]"


def _read_form(frame):
    try:
        return frame.evaluate(FORM_JS)
    except Exception:
        return {"inputs": [], "action": "", "method": "", "title": ""}


def _body_text(page, limit=4000):
    try:
        return page.inner_text("body")[:limit]
    except Exception:
        return ""


def _has_captcha(page):
    text = _body_text(page).lower()
    if any(hint in text for hint in CAPTCHA_HINTS):
        return True
    try:
        if page.locator('input[name*="captcha" i], input[id*="captcha" i]').count():
            return True
    except Exception:
        pass
    return False


def _looks_logged_in(page, base_host):
    try:
        current = page.url
    except Exception:
        return False
    host = urlparse(current).netloc.lower()
    if host != base_host:
        return False
    if _is_login_url(current):
        return False
    try:
        if page.locator("input[type=password]:visible").count():
            return False
    except Exception:
        pass
    return True


def _wait_success(page, base_host, timeout_s):
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if _looks_logged_in(page, base_host):
            return True
        try:
            page.wait_for_timeout(1000)
        except Exception:
            time.sleep(1)
    return _looks_logged_in(page, base_host)


def _pick_primary_cookie(cookies, host):
    if not cookies:
        return None, None
    weights = (
        ("tgc", 6),
        ("session", 5),
        ("jsessionid", 5),
        ("token", 3),
        ("auth", 2),
        ("ticket", 2),
        ("castgc", 2),
    )

    def score(cookie):
        name = str(cookie.get("name") or "").lower()
        value = str(cookie.get("value") or "")
        bonus = 0
        for word, weight in weights:
            if word in name:
                bonus = max(bonus, weight)
        if host and host in str(cookie.get("domain") or ""):
            bonus += 1
        return (bonus, len(value))

    best = max(cookies, key=score)
    return best.get("name"), best.get("domain")


def _mask(value, keep=0):
    text = str(value or "")
    if len(text) <= keep:
        return "*" * len(text)
    return text[:keep] + "*" * (len(text) - keep)


def _collect_requests(page, store):
    def on_request(request):
        try:
            if request.method.upper() != "POST":
                return
            if request.resource_type not in ("document", "xhr", "fetch"):
                return
            body = request.post_data or ""
            names = []
            for pair in body.split("&"):
                if "=" in pair:
                    names.append(pair.split("=", 1)[0])
            store.append(
                {
                    "method": request.method,
                    "url": request.url,
                    "resource_type": request.resource_type,
                    "content_type": request.headers.get("content-type", ""),
                    "field_names": names,
                    "body_preview": _mask(body, 40) if body else "",
                }
            )
        except Exception:
            pass

    page.on("request", on_request)


def _capture(domain, env, role, headless, manual_timeout_s):
    from playwright.sync_api import sync_playwright

    base_url = base_url_of(domain)
    base_host = domain
    username, password = get_account(env, role)
    posts = []
    shot = None

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=headless,
            args=["--window-size=1920,1080"]
            + ([] if headless else ["--start-maximized"]),
        )
        context = browser.new_context(
            ignore_https_errors=True,
            no_viewport=True,
            user_agent=UA_CHROME,
        )
        page = context.new_page()
        _collect_requests(page, posts)
        try:
            page.goto(base_url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(2500)

            if _looks_logged_in(page, base_host):
                raise RuntimeError(
                    "直接访问已处于登录态，未触发登录流程，无法抓取登录接口"
                )

            frame = None
            deadline = time.time() + 20
            while time.time() < deadline:
                frame = _find_login_frame(page)
                if frame:
                    break
                page.wait_for_timeout(1000)

            if not frame:
                if _has_captcha(page):
                    raise ManualRequired("登录页出现验证码，需要人工处理")
                raise RuntimeError("未找到密码输入框（可能是非常规登录页，请看截图）")

            login_url = page.url
            form_info = _read_form(frame)
            username_field, password_field = _pick_fields(form_info)
            if not password_field:
                raise RuntimeError("未识别到密码字段")

            _fill_login(frame, username_field, password_field, username, password)
            page.wait_for_timeout(300)
            try:
                _submit(frame)
            except Exception:
                frame.locator(pass_sel_of(frame)).first.press("Enter")

            page.wait_for_timeout(2000)
            if _has_captcha(page) and not _looks_logged_in(page, base_host):
                raise ManualRequired("登录页出现验证码 / 二次认证")

            if not _wait_success(page, base_host, 25):
                if _has_captcha(page):
                    raise ManualRequired("提交后出现验证码 / 二次认证")
                if headless:
                    raise ManualRequired("无头模式登录未成功，疑似需要人工介入")
                print("[discover] 未自动登录成功，请在浏览器里手动完成登录…")
                if not _wait_success(page, base_host, manual_timeout_s):
                    raise RuntimeError("人工登录超时，仍未回到业务系统")

            cookies = context.cookies()
            if not cookies:
                raise RuntimeError("登录后未获取到任何 Cookie")

            final_url = page.url
            primary_name, primary_domain = _pick_primary_cookie(cookies, base_host)
            cookie_domain = primary_domain or "." + ".".join(base_host.split(".")[-2:])
            cookie_names = [item.get("name") for item in cookies if item.get("name")]

            pass_name = (password_field or {}).get("name")
            login_posts = [
                item
                for item in posts
                if (pass_name and pass_name in item["field_names"])
                or _is_login_url(item["url"])
            ]
            login_post = login_posts[-1] if login_posts else None

            hidden_values = {}
            for item in form_info.get("inputs") or []:
                if item.get("type") == "hidden" and item.get("name"):
                    hidden_values[item["name"]] = item.get("value") or ""

            page_title = ""
            try:
                page_title = page.title()
            except Exception:
                pass

            profile = {
                "domain": domain,
                "base_url": base_url,
                "sso_url": _resolve_login_page_url(login_url),
                "login_title": page_title,
                "action": urljoin(login_url, form_info.get("action") or login_url),
                "method": (form_info.get("method") or "post").upper(),
                "user_field": (username_field or {}).get("name"),
                "pass_field": pass_name,
                "submit_field": "_eventId",
                "submit_value": "submit",
                "hidden_fields": list(
                    dict.fromkeys(
                        item.get("name")
                        for item in form_info.get("inputs") or []
                        if item.get("type") == "hidden" and item.get("name")
                    )
                ),
                "hidden_values": hidden_values,
                "login_post": login_post,
                "cookie_names": cookie_names,
                "primary_cookie": primary_name,
                "cookie_domain": cookie_domain,
                "extra_cookies": (profile_extra_cookies(env) if env else []),
                "final_url": final_url,
                "captured_at": datetime.now().isoformat(timespec="seconds"),
            }
            return profile
        except ManualRequired:
            shot = _screenshot(page, domain, "manual_required")
            raise
        except Exception:
            shot = _screenshot(page, domain, "discover_failed")
            if shot:
                print("[discover] 失败截图：%s" % shot)
            raise
        finally:
            context.close()
            browser.close()


def profile_extra_cookies(env):
    try:
        env_cfg = get_env(env)
    except Exception:
        return []
    result = []
    for item in env_cfg.get("extra_cookies") or []:
        if item and item.get("name"):
            result.append(
                {
                    "name": item["name"],
                    "value": str(item.get("value", "")),
                    "domain": item.get("domain")
                    or env_cfg.get("cookie", {}).get("domain"),
                    "path": item.get("path", "/"),
                }
            )
    return result


def _screenshot(page, domain, tag):
    try:
        directory = get_path("logs") / "screenshots"
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / (
            "login_%s_%s_%s.png" % (domain, tag, datetime.now().strftime("%H%M%S"))
        )
        page.screenshot(path=str(path), full_page=True)
        return str(path)
    except Exception:
        return None


def discover(domain=None, url=None, env=None, role="default", headless=None):
    """走一次真实登录，抓取配方并落盘。"""
    resolved = normalize_domain(domain or url)
    if not resolved:
        raise ValueError("必须提供 --domain 或 --url")
    env_name = env or load_config().get("default_env")
    if headless is None:
        headless = bool(browser_option("headless", True))

    try:
        profile = _capture(resolved, env_name, role, headless, 30)
    except ManualRequired as exc:
        if headless:
            print("[discover] %s，自动切换有头模式，请在浏览器中完成验证。" % exc)
            profile = _capture(resolved, env_name, role, False, 300)
        else:
            print("[discover] %s，等待人工完成（最长 5 分钟）…" % exc)
            profile = _capture(resolved, env_name, role, False, 300)

    path = save_profile(profile)
    print("[discover] 域名=%s" % profile["domain"])
    print("[discover] 登录页=%s" % profile["sso_url"])
    print("[discover] 提交=%s %s" % (profile["method"], profile["action"]))
    print(
        "[discover] 字段 user=%s pass=%s hidden=%d"
        % (profile["user_field"], profile["pass_field"], len(profile["hidden_fields"]))
    )
    print(
        "[discover] Cookie=%s 主Cookie=%s 域=%s"
        % (
            len(profile["cookie_names"]),
            profile["primary_cookie"],
            profile["cookie_domain"],
        )
    )
    print("[discover] 输出=%s" % path)
    return profile


def build_parser():
    parser = argparse.ArgumentParser(description="登录发现：抓取可重放的登录配方")
    parser.add_argument("--domain", help="业务域名，例如 <域名>")
    parser.add_argument("--url", help="业务页面地址（与 --domain 二选一）")
    parser.add_argument("--env", help="环境名（用于读账号与 Cookie 配置）")
    parser.add_argument("--role", default="default")
    parser.add_argument("--headed", action="store_true", help="有头模式")
    return parser


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        discover(
            domain=args.domain,
            url=args.url,
            env=args.env,
            role=args.role,
            headless=False if args.headed else None,
        )
    except Exception as exc:
        print("[discover] FAILED: %s" % exc)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
