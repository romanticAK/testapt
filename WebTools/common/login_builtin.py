# -*- coding: utf-8 -*-
"""内置登录适配器：通用 SSO 表单登录（CAS 风格）。

流程：GET sso_url 取 execution → POST 账号密码 → 读取配置指定的 Cookie。
适用于 signin*.midea.com 等 CAS 同构 SSO；其他认证方式请使用 project: 自定义适配器。

自定义适配器契约（放在项目内任意 .py）：
    def get_cookies(env=None, role="default"):
        return [{"name": "...", "value": "...", "domain": "...", "path": "/"}]
"""

import re

import requests

from .accounts import get_account
from .config import get_env

UA_FIREFOX = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:65.0) Gecko/20100101 Firefox/65.0"
)


def _extra_cookies(env_cfg):
    cookies = []
    for item in env_cfg.get("extra_cookies") or []:
        if not item or not item.get("name"):
            continue
        cookies.append(
            {
                "name": item["name"],
                "value": str(item.get("value", "")),
                "domain": item.get("domain") or env_cfg.get("cookie", {}).get("domain"),
                "path": item.get("path", "/"),
            }
        )
    return cookies


def get_cookies(env=None, role="default"):
    """登录并返回 Playwright cookie 列表。"""
    env_cfg = get_env(env)
    sso_url = env_cfg.get("sso_url")
    if not sso_url:
        raise KeyError("环境 %s 缺少 sso_url" % env_cfg.get("name"))

    username, password = get_account(env_cfg.get("name"), role)

    session = requests.Session()
    session.trust_env = False  # 绕系统代理（内网 SSO 常见坑）
    headers = {"User-Agent": UA_FIREFOX}

    resp = session.get(sso_url, headers=headers, timeout=20)
    matches = re.findall(r'name="execution"\s+value="(.+?)"', resp.text)
    execution = matches[0] if matches else "e1s1"

    session.post(
        sso_url,
        data={
            "username": username,
            "password": password,
            "_eventId": "submit",
            "execution": execution,
        },
        headers=headers,
        timeout=20,
    )

    cookie_cfg = env_cfg.get("cookie") or {}
    cookie_name = cookie_cfg.get("name")
    value = session.cookies.get(cookie_name) if cookie_name else None
    if not value:
        raise RuntimeError(
            "登录失败：未获取到 Cookie %s（账号 %s / 环境 %s）"
            % (cookie_name, username, env_cfg.get("name"))
        )

    cookies = [
        {
            "name": cookie_name,
            "value": value,
            "domain": cookie_cfg.get("domain"),
            "path": cookie_cfg.get("path", "/"),
        }
    ]
    cookies.extend(_extra_cookies(env_cfg))
    return cookies
