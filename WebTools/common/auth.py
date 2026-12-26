# -*- coding: utf-8 -*-
"""登录入口：通过适配器获取 Cookie 并注入 Playwright Context。

默认适配器 builtin:auto：
    配方存在 → 纯接口重放（requests，不开浏览器）；
    配方缺失/重放失败 → 自动用无头浏览器抓取一次登录接口，再重放。
硬性规则：日常登录禁止打开登录页做 UI 登录，一律接口取 Cookie 后注入。
"""

import importlib.util
from pathlib import Path
from urllib.parse import urlparse

from .config import browser_option, get_env, load_config, project_root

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


def _adapter_name():
    cfg = load_config()
    return ((cfg.get("login") or {}).get("adapter") or "builtin:auto").strip()


def _load_module_from_file(path):
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError("登录适配器不存在：%s" % path)
    spec = importlib.util.spec_from_file_location("test_toolman_login_adapter", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def env_domain(env=None):
    """从环境配置的 base_url 解析域名。"""
    base_url = get_env(env).get("base_url") or ""
    host = urlparse(base_url).netloc.split("@")[-1]
    return host.split(":")[0].lower() or None


def resolve_login(env=None, role="default", domain=None):
    """按配置返回可调用的登录适配器函数。"""
    adapter = _adapter_name()
    target_domain = domain or env_domain(env)

    if adapter in ("builtin:auto", "auto", "builtin:replay"):
        from . import login_replay

        return lambda: login_replay.get_cookies(
            domain=target_domain, env=env, role=role
        )

    if adapter.startswith("builtin:"):
        name = adapter.split(":", 1)[1]
        if name in ("cas", "sso", "midea_sso"):
            env_cfg = get_env(env)
            if not env_cfg.get("sso_url"):
                from . import login_replay

                return lambda: login_replay.get_cookies(
                    domain=target_domain, env=env, role=role
                )
            from . import login_builtin

            return lambda: login_builtin.get_cookies(env, role)
        if name == "auto":
            from . import login_replay

            return lambda: login_replay.get_cookies(
                domain=target_domain, env=env, role=role
            )
        raise ValueError("未知内置适配器：%s" % name)

    if adapter.startswith("project:"):
        rel = adapter.split(":", 1)[1]
        module = _load_module_from_file(project_root() / rel)
        if not hasattr(module, "get_cookies"):
            raise AttributeError("自定义适配器缺少 get_cookies(env, role)：%s" % rel)
        return lambda: module.get_cookies(env, role)

    raise ValueError(
        "无法识别的 login.adapter：%s（应为 builtin:auto / builtin:cas / project:xxx.py）"
        % adapter
    )


def inject_cookie(context, cookies):
    """把适配器返回的 cookie 列表注入 Playwright context。"""
    if not cookies:
        raise ValueError("cookie 列表为空，登录未成功")
    context.add_cookies(cookies)


def _looks_like_login(url):
    text = (url or "").lower()
    return any(hint in text for hint in LOGIN_HINTS)


def launch_logged_context(
    playwright, env=None, role="default", headless=None, domain=None
):
    """登录 + 启动浏览器 + 注入 Cookie，返回 (browser, context)。

    headless=None 时读取配置 browser.headless（默认 True：后台运行，不弹窗口）。
    只有需要人工看着跑（调试、验证码、二次认证）时才显式传 headless=False。
    """
    cookies = resolve_login(env, role, domain)()
    if headless is None:
        headless = bool(browser_option("headless", True))
    size = str(browser_option("window_size", "1920x1080")).replace("x", ",")
    args = ["--window-size=%s" % size]
    if not headless:
        args.append("--start-maximized")
    browser = playwright.chromium.launch(headless=headless, args=args)
    context = browser.new_context(
        ignore_https_errors=True,
        no_viewport=True,
        user_agent=UA_CHROME,
    )
    inject_cookie(context, cookies)
    return browser, context


def ensure_logged_in(page, env=None, role="default", domain=None):
    """页面被踢回登录页时，重新取 Cookie 注入并刷新一次。"""
    context = page.context
    current = ""
    try:
        current = page.url
    except Exception:
        pass
    if not _looks_like_login(current) and context.cookies():
        return False
    cookies = resolve_login(env, role, domain)()
    context.add_cookies(cookies)
    try:
        page.reload(wait_until="domcontentloaded", timeout=60000)
    except Exception:
        pass
    return True


def login(env=None, role="default", domain=None):
    """仅登录并返回第一个 cookie 的值（供 requests 类脚本复用）。"""
    cookies = resolve_login(env, role, domain)()
    return cookies[0]["value"]


def current_env(name=None):
    return get_env(name)


def current_domain(env=None, domain=None):
    return domain or env_domain(env)
