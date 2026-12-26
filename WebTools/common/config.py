# -*- coding: utf-8 -*-
"""配置加载：所有模块从这里读取环境、路径与登录策略。

配置文件位于公共库目录：WebTools/common/test-digital-human.config.yaml
"""

from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

CONFIG_REL = Path("WebTools/common") / "test-digital-human.config.yaml"

_cache = {"path": None, "data": None}


def project_root(start=None):
    """从当前文件向上查找配置文件，定位项目根目录。"""
    if start:
        p = Path(start).resolve()
        candidates = [p, *p.parents]
    else:
        p = Path(__file__).resolve()
        candidates = [p, *p.parents]
    for parent in candidates:
        if (parent / CONFIG_REL).exists():
            return parent
    return Path.cwd()


def config_path():
    return project_root() / CONFIG_REL


def load_config(path=None):
    """读取并缓存配置字典。"""
    target = Path(path) if path else config_path()
    key = str(target.resolve())
    if _cache["path"] == key and _cache["data"] is not None:
        return _cache["data"]
    if yaml is None:
        raise RuntimeError("缺少 PyYAML，请先执行：pip install pyyaml")
    if not target.exists():
        raise FileNotFoundError(
            "未找到配置文件 %s，请先运行 test-digital-human-bootstrap 初始化" % target
        )
    with open(target, "r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    _cache["path"] = key
    _cache["data"] = data
    return data


def reload_config(path=None):
    _cache["path"] = None
    _cache["data"] = None
    return load_config(path)


def default_env_name():
    return load_config().get("default_env")


def get_env(name=None):
    """返回指定环境的配置；缺省用 default_env。"""
    cfg = load_config()
    env_name = name or cfg.get("default_env")
    envs = cfg.get("envs") or {}
    if env_name not in envs:
        raise KeyError("配置中不存在环境：%s（可选：%s）" % (env_name, ", ".join(envs)))
    env = dict(envs[env_name])
    env["name"] = env_name
    env.setdefault("cookie", {})
    env.setdefault("extra_cookies", [])
    env.setdefault("policy", "confirm")
    return env


def env_policy(name=None):
    return get_env(name).get("policy", "confirm")


def browser_option(key, default=None):
    """读取配置 browser.<key>（headless / window_size 等）。"""
    browser = load_config().get("browser") or {}
    return browser.get(key, default)


def login_option(key, default=None):
    """读取配置 login.<key>（adapter / profile_dir 等）。"""
    login = load_config().get("login") or {}
    return login.get(key, default)


def get_path(key, default=None):
    """读取 paths.<key> 并解析为相对项目根的绝对路径。"""
    paths = load_config().get("paths") or {}
    value = paths.get(key, default)
    if value is None:
        raise KeyError("配置 paths 中缺少：%s" % key)
    p = Path(value)
    return p if p.is_absolute() else project_root() / p


def ensure_dir(path):
    p = Path(path)
    p.mkdir(parents=True, exist_ok=True)
    return p
