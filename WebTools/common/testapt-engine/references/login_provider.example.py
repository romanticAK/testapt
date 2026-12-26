# -*- coding: utf-8 -*-
"""兜底登录适配器示例（默认不需要！）。

只有在 `login_discover` + `login_replay` 都失败时才使用：
  - 密码在前端加密 / 验签 / 带一次性反爬 token
  - 客户端证书、硬件 Key、扫码等无法重放的认证
  - 已经有稳定的接口自动化登录脚本，直接包一层

使用方式（由 agent 现场复制到 config/login/，不要默认生成给用户）：
1. 复制本文件到 config/login/login_provider.py 并按实际接口修改；
2. 配置改为 login.adapter: "project:config/login/login_provider.py"。

契约：必须暴露 get_cookies(env=None, role="default")，返回 Playwright cookie 列表。
"""

import sys
from pathlib import Path

import requests


def _project_root():
    current = Path(__file__).resolve()
    for parent in [current, *current.parents]:
        if (parent / "WebTools/common/test-digital-human.config.yaml").exists():
            return parent
    return Path.cwd()


ROOT = _project_root()
COMMON_PARENT = ROOT / "WebTools"
if str(COMMON_PARENT) not in sys.path:
    sys.path.insert(0, str(COMMON_PARENT))


def get_cookies(env=None, role="default"):
    from common.accounts import get_account
    from common.config import get_env

    env_cfg = get_env(env)
    username, password = get_account(env_cfg["name"], role)

    # TODO: 替换为你现有的登录接口
    session = requests.Session()
    session.trust_env = False
    resp = session.post(
        env_cfg.get("sso_url") or env_cfg["base_url"],
        json={"username": username, "password": password},
        timeout=20,
    )
    resp.raise_for_status()
    token = resp.json().get("token")

    cookie_cfg = env_cfg.get("cookie") or {}
    cookies = [
        {
            "name": cookie_cfg.get("name"),
            "value": token,
            "domain": cookie_cfg.get("domain"),
            "path": cookie_cfg.get("path", "/"),
        }
    ]
    for item in env_cfg.get("extra_cookies") or []:
        cookies.append(
            {
                "name": item.get("name"),
                "value": item.get("value"),
                "domain": item.get("domain") or cookie_cfg.get("domain"),
                "path": item.get("path") or "/",
            }
        )
    return cookies
