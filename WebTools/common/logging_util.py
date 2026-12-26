# -*- coding: utf-8 -*-
"""日志与截图工具：脚本本地定义 log/shot 后必须调用 set_log(log) 以接入公共库。"""

from datetime import datetime
from pathlib import Path

from .config import get_path

_LOGGER = None


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _log_dir():
    try:
        d = get_path("logs", "Log")
    except Exception:
        d = Path("Log")
    d.mkdir(parents=True, exist_ok=True)
    return d


def make_log(name, log_dir=None):
    """生成日志函数 log(msg)，同时打印并写入 <logs>/<name>_<日期>.log。"""
    directory = Path(log_dir) if log_dir else _log_dir()
    directory.mkdir(parents=True, exist_ok=True)
    file_path = directory / ("%s_%s.log" % (name, datetime.now().strftime("%Y%m%d")))

    def log(msg):
        line = "[%s] %s" % (_now(), msg)
        print(line)
        with open(file_path, "a", encoding="utf-8") as f:
            f.write(line + "\n")

    log.path = str(file_path)
    return log


def set_log(log_func):
    global _LOGGER
    _LOGGER = log_func
    return log_func


def get_log():
    return _LOGGER


def make_shot(page, name, shot_dir=None):
    """页面截图并返回路径。"""
    base = Path(shot_dir) if shot_dir else _log_dir() / "screenshots"
    base.mkdir(parents=True, exist_ok=True)
    safe = "".join(c for c in str(name) if c not in '\\/:*?"<>|').strip() or "shot"
    path = base / ("%s_%s.png" % (safe, datetime.now().strftime("%H%M%S")))
    try:
        page.screenshot(path=str(path), full_page=True)
        if _LOGGER:
            _LOGGER("[截图] %s" % path)
    except Exception as exc:  # pragma: no cover
        if _LOGGER:
            _LOGGER("[截图失败] %s: %s" % (path, exc))
    return str(path)
