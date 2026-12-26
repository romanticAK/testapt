# -*- coding: utf-8 -*-
"""账号加载：按环境 + 角色取账号密码，禁止在脚本中写死密码。

支持两种写法（自动识别）：

1) 简单文本（可选，按默认环境读；已不再随项目提供）：
       默认账号：
       账号：zhangsan   密码：123456

       其它账号（法务）：
       账号：lisi       密码：654321

2) YAML 结构（多环境时用）：
       environments:
         uat:
           roles:
             default: {username: xxx, password: xxx}
             法务:     {username: xxx, password: xxx, note: 法务审批}
"""

import os
import re
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

from .config import load_config, project_root

_USER_RE = re.compile(
    r"(?:^|\s)(?:账号|帐号|帐户|用户名|用户)\s*[:：]\s*([^\s,，;；]+)"
)
_PASS_RE = re.compile(r"(?:^|\s)(?:密码|口令)\s*[:：]\s*([^\s,，;；]+)")
_SECTION_RE = re.compile(r"^\s*(.+?)\s*[:：]\s*$")
_STRUCT_RE = re.compile(r"^\s*environments\s*:", re.M)
_PLACEHOLDER_TITLES = {"账号", "帐号", "帐户", "用户", "用户名", "密码", "口令"}


def _unique(base, roles):
    if base not in roles:
        return base
    index = 2
    while "%s%d" % (base, index) in roles:
        index += 1
    return "%s%d" % (base, index)


def _role_from_section(title, roles):
    """把『默认账号 / 其它账号 / 其它账号（法务）』映射成角色名。"""
    text = title.strip()
    if "默认" in text:
        return _unique("default", roles)
    if "其他" in text or "其它" in text:
        return _unique("admin", roles)
    matched = re.search(r"[（(]([^（()）]+)[)）]", text)
    if matched:
        return _unique(matched.group(1).strip(), roles)
    name = re.sub(r"(账号|帐号|帐户|用户|列表)", "", text).strip(" ：:")
    return _unique(name or "default", roles)


def _parse_plain(text):
    """解析简单文本格式，返回 {role: {username, password}}。"""
    roles = {}
    section = None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        user_match = _USER_RE.search(line)
        pass_match = _PASS_RE.search(line)
        if user_match and pass_match:
            role = section or _unique("default", roles)
            roles[role] = {
                "username": user_match.group(1),
                "password": pass_match.group(1),
            }
            continue
        if "密码" in line or "口令" in line:
            continue
        sec = _SECTION_RE.match(line)
        if sec and not user_match:
            title = sec.group(1).strip()
            if title in _PLACEHOLDER_TITLES or not re.search(
                r"(账号|帐号|帐户|用户)", title
            ):
                continue
            section = _role_from_section(title, roles)
    return roles


def _plain_doc(text):
    if not re.search(r"(账号|帐号|帐户|用户)", text):
        return None
    roles = _parse_plain(text)
    env_name = load_config().get("default_env") or "default"
    return {"environments": {env_name: {"roles": roles}}}


def account_file():
    cfg = load_config()
    rel = (cfg.get("accounts") or {}).get("file")
    if not rel:
        raise KeyError("配置 accounts.file 未设置")
    p = Path(rel)
    return p if p.is_absolute() else project_root() / p


def load_accounts(path=None):
    target = Path(path) if path else account_file()
    if not target.exists():
        raise FileNotFoundError(
            "账号文件不存在：%s\n请先复制 config/accounts.example.yaml 为 config/accounts.local.yaml 并填写"
            % target
        )
    text = target.read_text(encoding="utf-8-sig")
    if not _STRUCT_RE.search(text):
        doc = _plain_doc(text)
        if doc is not None:
            return doc
        raise ValueError(
            "账号文件无法识别：%s\n请用「账号：xxx  密码：yyy」逐行填写，"
            "或使用 environments → roles 的 YAML 结构" % target
        )
    if yaml is None:
        raise RuntimeError("缺少 PyYAML，请先执行：pip install pyyaml")
    doc = yaml.safe_load(text) or {}
    if not isinstance(doc, dict):
        raise ValueError(
            "账号文件 YAML 结构不正确：%s\n应包含 environments → <env> → roles" % target
        )
    return doc


def list_roles(env=None):
    cfg = load_config()
    env_name = env or cfg.get("default_env")
    data = load_accounts()
    roles = ((data.get("environments") or {}).get(env_name) or {}).get("roles") or {}
    return list(roles.keys())


def list_accounts(env=None):
    """返回账号池：[{role, username, password}]，按用户名去重并保持配置顺序。"""
    cfg = load_config()
    env_name = env or cfg.get("default_env")
    data = load_accounts()
    roles = ((data.get("environments") or {}).get(env_name) or {}).get("roles") or {}
    result = []
    seen = set()
    for role, picked in roles.items():
        if not isinstance(picked, dict):
            continue
        username = picked.get("username")
        password = picked.get("password")
        if not (username and password) or username in seen:
            continue
        seen.add(username)
        result.append({"role": role, "username": username, "password": password})
    if not result:
        raise KeyError(
            "账号文件 %s 中 env=%s 没有可用账号" % (account_file(), env_name)
        )
    return result


def get_password(username, env=None):
    """按用户名从账号池取密码，未命中返回 None。"""
    for item in list_accounts(env):
        if item["username"] == username:
            return item["password"]
    return None


def get_account(env=None, role="default"):
    """返回 (username, password)。

    查找顺序：账号文件 → 环境变量 <ENV>_<ROLE>_USERNAME/PASSWORD → 报错。
    账号文件里的角色名大小写敏感；同时兼容 roles.default。
    """
    cfg = load_config()
    env_name = env or cfg.get("default_env")
    data = load_accounts()
    env_block = (data.get("environments") or {}).get(env_name) or {}
    roles = env_block.get("roles") or {}

    picked = roles.get(role)
    if picked is None and role == "default" and len(roles) == 1:
        role = next(iter(roles))
        picked = roles[role]

    if picked:
        username = picked.get("username")
        password = picked.get("password")
        if username and password:
            return username, password
        if role in roles:
            raise KeyError(
                "账号未填写完整 env=%s role=%s：请编辑 %s 填写 username/password"
                % (env_name, role, account_file())
            )

    env_key = str(env_name).upper()
    role_key = str(role).upper().replace("-", "_")
    username = os.environ.get("%s_%s_USERNAME" % (env_key, role_key))
    password = os.environ.get("%s_%s_PASSWORD" % (env_key, role_key))
    if username and password:
        return username, password

    if not roles:
        raise KeyError(
            "账号文件 %s 尚未填写任何账号（env=%s）：请按「账号：xxx  密码：yyy」填写后重试"
            % (account_file(), env_name)
        )

    raise KeyError(
        "未找到账号 env=%s role=%s；可用角色：%s。请检查账号文件或设置环境变量"
        % (env_name, role, ", ".join(roles.keys()))
    )
