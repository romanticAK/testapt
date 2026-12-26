# -*- coding: utf-8 -*-
"""用例执行契约：统一输出 RESULT / CHECKPOINT 与退出码。

输出格式（caselib.py 按行解析）：
  CHECKPOINT: 名称 | PASS|FAIL|SKIP | 详情
  RESULT: PASS|FAIL|BLOCKED
退出码：PASS=0  FAIL=1  BLOCKED=2

用法（脚本尾部）：
  from common.case_result import run, checkpoint, skip
  run(main, title="SIT 合同草稿提交")
或（模块级脚本，无法包 main）：
  from common.case_result import install
  install()
之后在各判定点调用 checkpoint(名称, True/False/None, 详情)。
"""

import atexit
import os
import sys
import traceback

_STATE = {"result": None, "checkpoints": [], "emitted": False, "title": "", "error": ""}


def _w(line):
    try:
        print(line, flush=True)
    except Exception:
        pass


def checkpoint(name, ok, detail=""):
    """记录检查点。ok=True -> PASS，False -> FAIL，None -> SKIP。"""
    status = "SKIP" if ok is None else ("PASS" if ok else "FAIL")
    name = str(name).replace("|", "/").replace("｜", "/").strip()
    detail = str(detail or "").replace("\n", " ").replace("|", "/").strip()
    _STATE["checkpoints"].append({"name": name, "status": status, "detail": detail})
    _w("CHECKPOINT: %s | %s | %s" % (name, status, detail))


def skip(name, detail=""):
    checkpoint(name, None, detail)


def mark_failed(reason=""):
    """业务判定失败（不立即退出，交给 finish 统一收尾）。"""
    if _STATE["result"] != "BLOCKED":
        _STATE["result"] = "FAIL"
    if reason:
        _STATE["error"] = str(reason)


def finish(result=None, detail="", code=None):
    """输出 RESULT 并按契约返回退出码；重复调用只输出一次。"""
    if _STATE["emitted"]:
        return (
            0
            if _STATE["result"] == "PASS"
            else (2 if _STATE["result"] == "BLOCKED" else 1)
        )
    res = (result or _STATE["result"] or "PASS").upper()
    if any(c["status"] == "FAIL" for c in _STATE["checkpoints"]) and res == "PASS":
        res = "FAIL"
    _STATE["result"] = res
    _STATE["emitted"] = True
    if detail:
        _w("[结果说明] %s" % str(detail).replace("\n", " "))
    _w("RESULT: %s" % res)
    return code if code is not None else {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[res]


def _classify(exc):
    """把异常映射为 (RESULT, 说明)。"""
    if isinstance(exc, KeyboardInterrupt):
        return "BLOCKED", "用户中断"
    if isinstance(exc, SystemExit):
        code = exc.code
        if code in (None, 0):
            return "PASS", ""
        if isinstance(code, int):
            return "FAIL", "SystemExit(%s)" % code
        return "BLOCKED", str(code)
    tb = traceback.format_exc().strip().splitlines()
    tail = tb[-1] if tb else exc.__class__.__name__
    return "FAIL", tail


def run(fn, title=""):
    """包装 main()：统一异常分类、输出 RESULT 并 sys.exit(契约码)。"""
    install(title)
    try:
        ret = fn()
    except BaseException as exc:  # noqa: BLE001
        res, msg = _classify(exc)
        sys.exit(finish(res, msg))
    if ret is False:
        mark_failed("main() 返回 False")
    sys.exit(finish())


def install(title=""):
    """模块级脚本用：注册 atexit + 异常钩子，退出时补输出 RESULT。"""
    if _STATE.get("installed"):
        return
    _STATE["installed"] = True
    _STATE["title"] = title or os.path.basename(sys.argv[0] or "")

    hook = sys.excepthook

    def _hook(exc_type, exc, tb):
        res, msg = _classify(exc)
        if res != "PASS":
            _STATE["origin"] = res
            if msg:
                _STATE["error"] = msg
        try:
            hook(exc_type, exc, tb)
        except Exception:
            pass

    sys.excepthook = _hook

    def _atexit():
        res = _STATE.get("origin")
        if res is None:
            has_fail = any(c["status"] == "FAIL" for c in _STATE["checkpoints"])
            res = "FAIL" if has_fail else "PASS"
        code = finish(res, _STATE.get("error", ""))
        try:
            sys.stdout.flush()
        except Exception:
            pass
        if code:
            os._exit(code)

    atexit.register(_atexit)
