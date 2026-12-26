# -*- coding: utf-8 -*-
"""前端仓库静态探查：从本地/远端 git 仓库提取路由/菜单/未挂载视图，对账并更新 testassets 图谱。

定位：
- 只读扫描前端代码（不启动浏览器、不运行页面），回答“代码里有哪些页面/路由/菜单”；
- 新页面默认写入 `status=partial`（代码存在 ≠ 运行时已验证），evidence 记录 `frontend:<文件>:<行号>`；
- 不覆盖已有 verified 节点，不自动删除图谱页面（源码消失只列为 deprecated 候选）；
- 菜单若来自后端接口（代码里找不到静态菜单），只报告缺口，入口边仍由 explore 对账补。

仓库来源（优先级从高到低）：
1. 命令行参数：`--repo <URL或本地目录>`（可配 `--branch` / `--src` / `--prefix` 临时覆盖）
2. `config/codescan.yaml` 中 `targets.<scope>`（引用 `repos.<名称>`，或内联 url/branch/path/src/prefix）
3. 都没有 → 不处理：打印提示后返回 0，不扫描、不写图谱。

config/codescan.yaml 示例（本地配置，不进版本库，工具不自动创建）：
    root: "Log/frontend"                # 可选：本地克隆根目录（相对项目根，默认 Log/frontend）
    repos:
      glegal-web:
        url: "https://git.midea.com/xxx/glegal-web.git"   # 也支持 git@ SSH / 本机目录
        branch: "develop"
        src: "src"                      # 可选，默认 src
        # path: "Log/frontend/glegal-web"                 # 可选，默认 <root>/<仓库名>
    targets:
      contract:
        repo: "glegal-web"
        prefix: "/contract"
      case:                             # 也支持内联：{url, branch, path, src, prefix}
        repo: "glegal-web"
        prefix: "/case"

同步策略（默认自动 fetch + 切到配置分支；`--no-pull` 跳过，只扫本地现状）：
- 本地目录不存在 → `git clone --depth 1 --branch <branch> --single-branch <url> <dir>`
- 已存在且是 git 仓库 → 工作区干净时 `git fetch --depth 1 origin <branch>` + `checkout -B <branch> FETCH_HEAD`；
  有未提交改动/未跟踪文件、origin 地址不一致、不是 git 仓库 → 警告后按本地现状扫描（不覆盖用户改动）；
- `--repo` 给本地目录时直接扫描该目录，不做 git 操作。拉取使用本机 git 凭据，配置里不放密钥。

常用命令：
    python WebTools/common/frontscan.py --scope contract                      # 读取 config/codescan.yaml
    python WebTools/common/frontscan.py --scope contract --write
    python WebTools/common/frontscan.py --repo D:/code/glegal-web --scope contract
    python WebTools/common/frontscan.py --repo git@git.midea.com:legal/glegal-web.git --branch develop --scope contract
    python WebTools/common/frontscan.py --scope contract --no-pull            # 不拉取，扫本地缓存

输出：
- 中间 JSON：Log/frontscan/<YYYYMMDD>/<repo名>-routes.json（routes/menus/views_unrouted/warnings/repo_branch/repo_commit/repo_dirty/synced_at）
- 终端差异报告：新增页面 / 标题变化 / 路由变化 / 图谱有源码无 / 菜单入口 / 未挂载视图
"""

import argparse
import json
import re
import subprocess
import sys
from bisect import bisect_right
from datetime import datetime
from pathlib import Path

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

try:
    from . import graphlib as gl
    from . import kb
    from .config import project_root
except ImportError:  # 允许 python WebTools/common/frontscan.py 直接运行
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from common import graphlib as gl
    from common import kb
    from common.config import project_root

CODESCAN_REL = Path("config") / "codescan.yaml"

SKIP_DIRS = {
    "node_modules",
    "dist",
    "build",
    "unpackage",
    ".git",
    ".svn",
    ".idea",
    ".vscode",
    "coverage",
    "__pycache__",
    "static",
    "public",
}
ROUTE_FILE_RE = re.compile(
    r"(^|/)(router|routes?|constant[_-]?routes?|async[_-]?routes?)(/|\.|$)", re.I
)
MENU_FILE_RE = re.compile(
    r"(menu|menus|nav|sidebar|layout|routes?|router|config)", re.I
)
KEY_RE = re.compile(r"""(?P<q>['"]?)(?P<key>[A-Za-z_$][A-Za-z0-9_$-]*)(?P=q)\s*:\s*""")
IMPORT_RE = re.compile(r"""import\(\s*['"]([^'"]+)['"]\s*\)""")
ROLES_RE = re.compile(r"""['"]([^'"]+)['"]""")


def _now():
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _today():
    return datetime.now().strftime("%Y-%m-%d")


def _rel(repo, path):
    try:
        return str(Path(path).resolve().relative_to(Path(repo).resolve())).replace(
            "\\", "/"
        )
    except Exception:
        return str(path).replace("\\", "/")


# ------------------------- 文本解析 -------------------------


def _strip_comments(text):
    """去掉 JS 注释但保留换行与字符串，保证偏移/行号基本不变。"""
    out = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if c in ("'", '"', "`"):
            quote = c
            out.append(c)
            i += 1
            while i < n:
                ch = text[i]
                out.append(ch)
                if ch == "\\" and i + 1 < n:
                    out.append(text[i + 1])
                    i += 2
                    continue
                i += 1
                if ch == quote:
                    break
            continue
        if c == "/" and nxt == "/":
            while i < n and text[i] != "\n":
                out.append(" ")
                i += 1
            continue
        if c == "/" and nxt == "*":
            out.append("  ")
            i += 2
            while i < n and not (text[i] == "*" and i + 1 < n and text[i + 1] == "/"):
                out.append("\n" if text[i] == "\n" else " ")
                i += 1
            out.append("  ")
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _line_starts(text):
    starts = [0]
    for m in re.finditer(r"\n", text):
        starts.append(m.end())
    return starts


def _line_of(starts, pos):
    lo, hi = 0, len(starts) - 1
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if starts[mid] <= pos:
            lo = mid
        else:
            hi = mid - 1
    return lo + 1


def _string_value(clean, pos):
    """读取 pos 处的字符串字面量，返回 (value, end_pos)；非字符串返回 (None, pos)。"""
    n = len(clean)
    while pos < n and clean[pos] in " \t\r\n":
        pos += 1
    if pos >= n or clean[pos] not in ("'", '"', "`"):
        return None, pos
    quote = clean[pos]
    i = pos + 1
    buf = []
    while i < n:
        ch = clean[i]
        if ch == "\\" and i + 1 < n:
            buf.append(clean[i + 1])
            i += 2
            continue
        if ch == quote:
            value = "".join(buf)
            if quote == "`" and "${" in value:
                return None, i + 1
            return value, i + 1
        if quote != "`" and ch == "\n":
            return None, pos
        buf.append(ch)
        i += 1
    return None, pos


def _array_strings(clean, pos):
    n = len(clean)
    while pos < n and clean[pos] in " \t\r\n":
        pos += 1
    if pos >= n or clean[pos] != "[":
        return None
    depth = 0
    end = pos
    while end < n:
        if clean[end] == "[":
            depth += 1
        elif clean[end] == "]":
            depth -= 1
            if depth == 0:
                end += 1
                break
        end += 1
    return ROLES_RE.findall(clean[pos:end])


def _parse_objects(clean):
    """扫描花括号对象，返回对象列表（含 start/end/parent/line 与键值）。"""
    starts = _line_starts(clean)
    objs = []
    stack = []
    n = len(clean)
    i = 0
    while i < n:
        c = clean[i]
        if c in ("'", '"', "`"):
            _, j = _string_value(clean, i)
            i = j if j > i else i + 1
            continue
        if c == "{":
            parent = stack[-1] if stack else None
            is_meta = bool(re.search(r"meta\s*:\s*$", clean[max(0, i - 20) : i]))
            frame = {
                "start": i,
                "end": n,
                "parent": parent,
                "is_meta": is_meta,
                "line": _line_of(starts, i),
                "keys": {},
            }
            objs.append(frame)
            stack.append(frame)
            i += 1
            continue
        if c == "}":
            if stack:
                stack.pop()["end"] = i
            i += 1
            continue
        i += 1

    if not objs:
        return objs

    # 键值分配：把每个 key 归到包含它的最内层对象（对象按 start 递增，回溯栈深度即可）
    obj_starts = [obj["start"] for obj in objs]

    def owner_of(pos):
        idx = bisect_right(obj_starts, pos - 1) - 1
        while idx >= 0:
            if objs[idx]["end"] > pos:
                return objs[idx]
            idx -= 1
        return None

    for m in KEY_RE.finditer(clean):
        pos = m.start()
        if clean[max(0, pos - 1)] in ("\\",):
            continue
        key = m.group("key")
        obj = owner_of(pos)
        if obj is None or key in obj["keys"]:
            continue
        vpos = m.end()
        value = None
        raw_end = vpos
        if key in ("path", "title", "label", "name", "redirect", "component"):
            value, raw_end = _string_value(clean, vpos)
            if value is None and key == "component":
                tail = clean[vpos : vpos + 300]
                # 先判标识符写法（component: Layout,），避免误抓子路由里的 import(...)
                ident = re.match(r"\s*([A-Za-z_$][\w$]*)\s*(?=[,}\]\n\r])", tail)
                if ident and ident.group(1) not in (
                    "import",
                    "async",
                    "function",
                    "defineAsyncComponent",
                    "resolve",
                ):
                    value = ident.group(1)
                    raw_end = vpos + ident.end()
                elif "import(" in tail:
                    imp = IMPORT_RE.search(tail)
                    if imp:
                        value = imp.group(1)
                        raw_end = vpos + imp.end()
        elif key == "hidden":
            tail = clean[vpos : vpos + 10]
            mval = re.match(r"\s*(true|false)", tail)
            if mval:
                value = mval.group(1) == "true"
                raw_end = vpos + mval.end()
        elif key in ("roles", "permissions", "role"):
            arr = _array_strings(clean, vpos)
            if arr is not None:
                value = arr
            else:
                sval, _ = _string_value(clean, vpos)
                if sval is not None:
                    value = [sval]
        elif key in ("to", "url", "href"):
            value, raw_end = _string_value(clean, vpos)
        obj["keys"][key] = value

    # meta 对象键回填到父对象
    for obj in objs:
        if not obj["is_meta"]:
            continue
        parent = obj["parent"]
        if parent is None:
            continue
        for k, v in obj["keys"].items():
            if k in ("title", "name", "hidden", "roles", "permissions", "role"):
                parent["keys"].setdefault(k, v)
    return objs


def _norm_route(path):
    if not isinstance(path, str):
        return ""
    p = path.strip()
    if p.startswith("http://") or p.startswith("https://"):
        if "#" in p:
            p = p.split("#", 1)[1]
        else:
            return ""
    if "#/" in p:
        p = p.split("#", 1)[1]
    p = p.split("?", 1)[0].strip()
    if not p:
        return ""
    if not p.startswith("/"):
        p = "/" + p
    p = re.sub(r"/+", "/", p)
    if len(p) > 1 and p.endswith("/"):
        p = p.rstrip("/")
    return p


def _norm_pattern(path):
    p = _norm_route(path)
    p = re.sub(r":[A-Za-z_][A-Za-z0-9_]*", "{}", p)
    p = re.sub(r"\{[^/}]+\}", "{}", p)
    p = re.sub(r"/+", "/", p)
    return p


def _join_path(parent, child):
    if not parent:
        return _norm_route(child)
    if not child:
        return _norm_route(parent)
    child = child.strip()
    if child.startswith("/"):
        return _norm_route(child)
    return _norm_route(parent.rstrip("/") + "/" + child)


def _walk_files(base, suffixes):
    if not base.exists():
        return []
    found = []
    for path in base.rglob("*"):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.relative_to(base).parts[:-1]):
            continue
        if path.suffix.lower() in suffixes:
            found.append(path)
    return found


# ------------------------- 仓库扫描 -------------------------


def detect_framework(repo):
    pkg = repo / "package.json"
    info = {
        "name": repo.name,
        "framework": "unknown",
        "router": "unknown",
        "hash": True,
    }
    if not pkg.exists():
        return info
    try:
        data = json.loads(pkg.read_text(encoding="utf-8-sig"))
    except Exception:
        return info
    info["name"] = data.get("name") or repo.name
    deps = {}
    for key in ("dependencies", "devDependencies"):
        deps.update(data.get(key) or {})
    if "vue-router" in deps:
        ver = str(deps["vue-router"])
        info["framework"] = "vue-router"
        info["router"] = "vue-router" + (
            "4" if ver.startswith(("4", "^4", "~4")) else "3"
        )
    elif "react-router-dom" in deps or "react-router" in deps:
        info["framework"] = "react-router"
        info["router"] = "react-router"
    elif "@umijs/max" in deps or "umi" in deps:
        info["framework"] = "umi"
        info["router"] = "umi-convention"
    elif "@angular/router" in deps:
        info["framework"] = "angular"
        info["router"] = "angular-router"
    elif "vue" in deps:
        info["framework"] = "vue"
    info["deps"] = {
        k: v
        for k, v in deps.items()
        if k in ("vue", "vue-router", "react", "react-router-dom", "umi", "@umijs/max")
    }
    return info


def _route_files(src):
    files = []
    for path in _walk_files(src, {".js", ".ts", ".mjs", ".jsx", ".tsx"}):
        rel = path.as_posix()
        if "/pages/" in rel or "/views/" in rel or "/components/" in rel:
            continue
        if ROUTE_FILE_RE.search(rel):
            files.append(path)
    return sorted(files)


def extract_routes(repo, src, framework, warnings):
    routes = []
    seen = set()
    files = _route_files(src)
    if framework in ("umi", "umi-convention"):
        warnings.append(
            "umi 约定式路由：未找到显式路由文件时将尝试从 src/pages 目录推导"
        )
    for path in files:
        try:
            raw = path.read_text(encoding="utf-8-sig", errors="replace")
        except Exception as exc:
            warnings.append("读取失败 %s：%s" % (_rel(repo, path), exc))
            continue
        clean = _strip_comments(raw)
        objs = _parse_objects(clean)
        rel = _rel(repo, path)
        for obj in objs:
            k = obj["keys"]
            p = k.get("path")
            if p is None:
                # 兼容 to/url 形式的路由声明
                if k.get("component") and (k.get("to") or k.get("url")):
                    p = k.get("to") or k.get("url")
                else:
                    continue
            if not isinstance(p, str) or not p.strip():
                continue
            parent_path = ""
            anc = obj["parent"]
            while anc is not None:
                if isinstance(anc["keys"].get("path"), str):
                    parent_path = anc["keys"]["path"]
                    break
                anc = anc["parent"]
            full = _join_path(parent_path, p) if parent_path else _norm_route(p)
            if not full or full in ("*", "/*") or ":pathMatch" in full:
                continue
            pattern = _norm_pattern(full)
            if pattern in seen:
                continue
            seen.add(pattern)
            title = k.get("title") or k.get("label") or ""
            roles = k.get("roles") or k.get("permissions") or k.get("role") or []
            if isinstance(roles, str):
                roles = [roles]
            hidden = k.get("hidden")
            comp = str(k.get("component") or "")
            if not comp:
                continue  # 无组件声明 = 布局/父级占位路由，不是页面
            if (
                "/" not in comp
                and "." not in comp
                and re.search(r"layout$", comp, re.I)
            ):
                continue  # Layout/BasicLayout 等布局壳，不是页面
            routes.append(
                {
                    "path": full,
                    "pattern": pattern,
                    "route": "/index.html#" + full,
                    "title": str(title or k.get("name") or "").strip(),
                    "name": str(k.get("name") or "").strip(),
                    "component": str(comp),
                    "redirect": k.get("redirect"),
                    "hidden": bool(hidden) if hidden is not None else False,
                    "roles": [str(r) for r in roles if str(r).strip()],
                    "file": rel,
                    "line": obj["line"],
                }
            )
    if not routes and framework == "unknown" and not files:
        warnings.append("未找到路由文件（可确认仓库结构或补充 --src 子目录）")
    return routes, files


def _menu_files(src, route_files):
    files = []
    route_set = {p.resolve() for p in route_files}
    for path in _walk_files(src, {".js", ".ts", ".mjs", ".json", ".jsx", ".tsx"}):
        rel = path.as_posix()
        if "/pages/" in rel or "/views/" in rel or "/components/" in rel:
            continue
        if path.suffix == ".json" and "menu" not in path.name.lower():
            continue
        if MENU_FILE_RE.search(rel):
            files.append(path)
    files = sorted(set(files) | {p for p in route_files if p.resolve() in route_set})
    return files


def extract_menus(repo, src, route_files, warnings):
    menus = []
    seen = set()
    route_set = {p.resolve() for p in route_files}
    for path in _menu_files(src, route_files):
        try:
            if path.stat().st_size > 800 * 1024:
                continue
            raw = path.read_text(encoding="utf-8-sig", errors="replace")
        except Exception:
            continue
        if path.suffix == ".json":
            try:
                data = json.loads(raw)
            except Exception:
                continue
            _walk_json_menus(data, None, _rel(repo, path), menus, seen)
            continue
        clean = _strip_comments(raw)
        objs = _parse_objects(clean)
        rel = _rel(repo, path)
        in_route_file = path.resolve() in route_set
        for obj in objs:
            k = obj["keys"]
            if k.get("component"):
                continue  # 路由对象不是菜单
            if (
                in_route_file
                and k.get("path")
                and not (k.get("to") or k.get("url") or k.get("href"))
            ):
                continue  # 路由文件里以 path 声明的是路由节点，不作为菜单
            text = k.get("title") or k.get("label") or k.get("meta_title")
            p = k.get("path") or k.get("to") or k.get("url") or k.get("href")
            if not isinstance(p, str) or not isinstance(text, str):
                continue
            route = _norm_route(p)
            if not route.startswith("/") or route == "/":
                continue
            parent_text = ""
            anc = obj["parent"]
            while anc is not None:
                ak = anc["keys"]
                if not ak.get("component"):
                    t = ak.get("title") or ak.get("label") or ak.get("name")
                    if isinstance(t, str) and t.strip():
                        parent_text = t.strip()
                        break
                anc = anc["parent"]
            sig = (text.strip(), route, parent_text)
            if sig in seen:
                continue
            seen.add(sig)
            menus.append(
                {
                    "text": text.strip(),
                    "route": route,
                    "parent": parent_text,
                    "file": rel,
                    "line": obj["line"],
                }
            )
    # 菜单父容器（路径是其他菜单项的前缀）：保留子项的父名，容器本身不要求对应页面
    all_routes = [m["route"].rstrip("/") for m in menus]
    menus = [
        m
        for m in menus
        if not any(
            o != m["route"].rstrip("/") and o.startswith(m["route"].rstrip("/") + "/")
            for o in all_routes
        )
    ]
    return menus


def _walk_json_menus(node, parent, rel, out, seen):
    if isinstance(node, list):
        for item in node:
            _walk_json_menus(item, parent, rel, out, seen)
    elif isinstance(node, dict):
        text = node.get("title") or node.get("label") or node.get("name")
        p = node.get("path") or node.get("to") or node.get("url") or node.get("href")
        route = _norm_route(p) if isinstance(p, str) else ""
        cur = parent
        has_children = any(
            isinstance(node.get(k), list) and node.get(k)
            for k in ("children", "items", "routes", "subMenus")
        )
        if isinstance(text, str) and text.strip():
            if route.startswith("/") and route != "/":
                sig = (text.strip(), route, parent or "")
                if sig not in seen:
                    seen.add(sig)
                    out.append(
                        {
                            "text": text.strip(),
                            "route": route,
                            "parent": parent or "",
                            "file": rel,
                            "line": 0,
                        }
                    )
            if route in ("", "/") or has_children:
                cur = text.strip()
        for key in ("children", "items", "routes", "subMenus"):
            if key in node:
                _walk_json_menus(node[key], cur, rel, out, seen)


def _view_files(src):
    views = []
    for base in (src / "views", src / "pages"):
        if base.exists():
            for path in _walk_files(base, {".vue", ".tsx", ".jsx", ".ts", ".js"}):
                if path.name.endswith((".d.ts", ".spec.ts", ".test.ts")):
                    continue
                views.append(path)
    return views


def _norm_view_ref(ref):
    ref = str(ref or "").strip()
    if not ref:
        return ""
    ref = ref.replace("\\", "/")
    ref = re.sub(r"^@/", "src/", ref)
    ref = re.sub(r"^~@/", "src/", ref)
    ref = re.sub(r"^\.\./+", "", ref)
    ref = re.sub(r"^\./", "", ref)
    ref = re.sub(r"\.(vue|tsx|jsx|ts|js)$", "", ref)
    ref = re.sub(r"/index$", "", ref)
    return ref.lower()


def find_unrouted_views(repo, src, routes):
    refs = set()
    for r in routes:
        comp = r.get("component") or ""
        if comp and ("/" in comp or "." in comp):
            nref = _norm_view_ref(comp)
            if nref:
                refs.add(nref)
                refs.add(nref.replace("src/", "", 1))
    out = []
    for path in _view_files(src):
        rel = _rel(repo, path)
        n = _norm_view_ref(rel)
        n2 = n.replace("src/", "", 1)
        n_dir = re.sub(r"/index$", "", n)
        if n in refs or n2 in refs or n_dir in refs:
            continue
        out.append(rel)
    return sorted(out)


def scan_repo(repo, src_dir="src", meta=None):
    repo = Path(repo).resolve()
    src = repo / src_dir if src_dir else repo
    if not src.exists():
        src = repo
    warnings = []
    info = detect_framework(repo)
    routes, files = extract_routes(repo, src, info["framework"], warnings)
    if not routes:
        # 兼容 src 子目录猜测
        for cand in ("src", "app", "web", "frontend/src"):
            alt = repo / cand
            if alt.exists() and alt != src:
                r2, f2 = extract_routes(repo, alt, info["framework"], warnings)
                if r2:
                    src, routes, files = alt, r2, f2
                    break
    menus = extract_menus(repo, src, files, warnings)
    views_unrouted = find_unrouted_views(repo, src, routes)
    data = {
        "repo": str(repo),
        "repo_name": info.get("name") or repo.name,
        "scanned_at": _now(),
        "src": _rel(repo, src),
        "framework": info["framework"],
        "router": info["router"],
        "route_files": [_rel(repo, p) for p in files],
        "menu_source": "frontend_static" if menus else "unknown(可能为后端接口返回)",
        "routes": routes,
        "menus": menus,
        "views_unrouted": views_unrouted,
        "warnings": warnings,
    }
    if meta:
        for key in ("repo_branch", "repo_commit", "repo_dirty", "synced_at"):
            data[key] = meta.get(key, "" if key != "repo_dirty" else False)
    return data


# ------------------------- 仓库配置与同步 -------------------------


def codescan_config_path():
    return project_root() / CODESCAN_REL


def load_codescan_config():
    """读取 config/codescan.yaml；不存在或解析失败返回 ({}, 提示或 None)。"""
    path = codescan_config_path()
    if not path.exists():
        return {}, None
    try:
        if yaml is None:
            return {}, "缺少 PyYAML，无法读取 %s" % path
        with open(path, "r", encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
        if not isinstance(data, dict):
            return {}, "配置格式不是映射：%s" % path
        return data, None
    except Exception as exc:
        return {}, "读取配置失败 %s：%s" % (path, exc)


def _is_remote_url(value):
    if not isinstance(value, str):
        return False
    v = value.strip()
    if v.startswith(("http://", "https://", "ssh://", "git://", "file://")):
        return True
    return bool(re.match(r"^[\w.-]+@[\w.-]+:", v))


def _repo_name_from_url(url):
    text = str(url or "").strip().rstrip("/\\")
    if not text:
        return ""
    name = re.split(r"[/:\\]", text)[-1]
    name = re.sub(r"\.git$", "", name, flags=re.I)
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._-")
    return name


def _resolve_config_path(value):
    p = Path(str(value))
    return p if p.is_absolute() else project_root() / p


def resolve_target(cfg, scope, args):
    """合并命令行与 config/codescan.yaml 的目标；都没有返回 None（不处理）。"""
    cfg = cfg or {}
    repos = cfg.get("repos") or {}
    targets = cfg.get("targets") or {}
    raw = targets.get(scope)
    if raw is None:
        raw = repos.get(scope)
    if isinstance(raw, str):
        raw = {"repo": raw}
    merged = {}
    repo_name = None
    source = ""
    if isinstance(raw, dict):
        repo_name = raw.get("repo") or raw.get("name")
        base = repos.get(repo_name) if repo_name else None
        if isinstance(base, dict):
            merged.update(base)
        merged.update({k: v for k, v in raw.items() if k != "repo"})
        if not repo_name:
            repo_name = merged.get("name")
        source = "config"
    cli_repo = getattr(args, "repo", None)
    cli_branch = getattr(args, "branch", None)
    cli_src = getattr(args, "src", None)
    cli_prefix = getattr(args, "prefix", None)
    if cli_repo is not None and str(cli_repo).strip():
        value = str(cli_repo).strip()
        if not _is_remote_url(value):
            value = str(Path(value).resolve())
        merged["url"] = value
        merged.pop("path", None)
        merged["cli_repo"] = True
        repo_name = None
        source = "cli+config" if source else "cli"
    if cli_branch is not None and str(cli_branch).strip():
        merged["branch"] = str(cli_branch).strip()
        source = (source + "+cli") if source else "cli"
    if cli_src is not None and str(cli_src).strip():
        merged["src"] = str(cli_src).strip()
    if cli_prefix is not None and str(cli_prefix).strip():
        merged["prefix"] = str(cli_prefix).strip()
    url = str(merged.get("url") or "").strip()
    path = str(merged.get("path") or "").strip()
    if not url and not path:
        return None
    if repo_name:
        repo_name = str(repo_name)
    elif url:
        repo_name = _repo_name_from_url(url)
    return {
        "url": url,
        "path": path,
        "branch": str(merged.get("branch") or "").strip(),
        "src": str(merged.get("src") or "src").strip() or "src",
        "prefix": merged.get("prefix"),
        "repo_name": repo_name or "frontend",
        "root": str(cfg.get("root") or "Log/frontend"),
        "cli_repo": bool(merged.get("cli_repo")),
        "source": source or "config",
    }


def _run_git(git_args, cwd=None, timeout=120):
    return subprocess.run(
        ["git"] + list(git_args),
        cwd=str(cwd) if cwd else None,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def _git_err(result):
    text = (result.stderr or result.stdout or "").strip()
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    return " | ".join(lines[-4:]) if lines else ("exit=%s" % result.returncode)


def git_meta(repo_dir):
    meta = {"repo_branch": "", "repo_commit": "", "repo_dirty": False}
    try:
        r = _run_git(["rev-parse", "--is-inside-work-tree"], repo_dir, 15)
        if r.returncode != 0 or r.stdout.strip() != "true":
            return meta
        r = _run_git(["rev-parse", "--abbrev-ref", "HEAD"], repo_dir, 15)
        if r.returncode == 0:
            meta["repo_branch"] = r.stdout.strip()
        r = _run_git(["rev-parse", "HEAD"], repo_dir, 15)
        if r.returncode == 0:
            meta["repo_commit"] = r.stdout.strip()
        r = _run_git(["status", "--porcelain"], repo_dir, 30)
        if r.returncode == 0:
            meta["repo_dirty"] = bool(r.stdout.strip())
    except Exception:
        pass
    return meta


def _is_git_repo(path):
    try:
        r = _run_git(["rev-parse", "--is-inside-work-tree"], path, 15)
        return r.returncode == 0 and r.stdout.strip() == "true"
    except Exception:
        return False


def _norm_remote(url):
    text = str(url or "").strip().rstrip("/")
    return re.sub(r"\.git$", "", text, flags=re.I)


def prepare_repo(target, pull=True, timeout=120, log=print):
    """按目标配置准备本地仓库目录；返回 (repo_path, meta, notes)。失败抛 RuntimeError。"""
    url = str(target.get("url") or "").strip()
    branch = str(target.get("branch") or "").strip()
    notes = []
    synced_at = ""

    if url and not _is_remote_url(url):
        local = Path(url)
        if not target.get("cli_repo"):
            local = _resolve_config_path(url)
        local = local.resolve()
        if not local.is_dir():
            raise RuntimeError("本地仓库目录不存在：%s" % local)
        notes.append("使用本地目录（不做 git 更新）：%s" % local)
        meta = git_meta(local)
        meta["synced_at"] = ""
        return local, meta, notes

    if target.get("path"):
        local = _resolve_config_path(target["path"])
    else:
        root = Path(target.get("root") or "Log/frontend")
        base = root if root.is_absolute() else project_root() / root
        local = base / (target.get("repo_name") or "frontend")
    local = local.resolve()

    if local.exists():
        if not _is_git_repo(local):
            notes.append("目录存在但不是 git 仓库，按现状扫描（不更新）：%s" % local)
            meta = git_meta(local)
            meta["synced_at"] = ""
            return local, meta, notes
        if not pull:
            notes.append("跳过更新（--no-pull），扫描本地现状：%s" % local)
            meta = git_meta(local)
            meta["synced_at"] = ""
            return local, meta, notes
        try:
            origin = _run_git(["remote", "get-url", "origin"], local, 15)
        except Exception as exc:
            raise RuntimeError("读取 git remote 失败：%s" % exc)
        if origin.returncode != 0:
            notes.append("未配置 origin 远端，跳过更新，按现状扫描：%s" % local)
            meta = git_meta(local)
            meta["synced_at"] = ""
            return local, meta, notes
        if url and _norm_remote(origin.stdout) != _norm_remote(url):
            notes.append(
                "origin 地址与配置不一致（本地=%s），跳过更新，按现状扫描"
                % origin.stdout.strip()
            )
            meta = git_meta(local)
            meta["synced_at"] = ""
            return local, meta, notes
        meta = git_meta(local)
        if meta.get("repo_dirty"):
            notes.append(
                "工作区有未提交改动/未跟踪文件，跳过更新，按现状扫描：%s" % local
            )
            meta["synced_at"] = ""
            return local, meta, notes
        if branch:
            try:
                r = _run_git(
                    ["fetch", "--depth", "1", "origin", branch], local, timeout
                )
            except subprocess.TimeoutExpired:
                raise RuntimeError(
                    "git fetch 超时（%ss）：origin/%s" % (timeout, branch)
                )
            if r.returncode != 0:
                raise RuntimeError(
                    "git fetch 失败（origin/%s）：%s" % (branch, _git_err(r))
                )
            try:
                r = _run_git(
                    ["checkout", "-q", "-B", branch, "FETCH_HEAD"], local, timeout
                )
            except subprocess.TimeoutExpired:
                raise RuntimeError("git checkout 超时（%ss）" % timeout)
            if r.returncode != 0:
                raise RuntimeError("git checkout %s 失败：%s" % (branch, _git_err(r)))
        else:
            try:
                r = _run_git(["pull", "--ff-only", "-q"], local, timeout)
            except subprocess.TimeoutExpired:
                raise RuntimeError("git pull 超时（%ss）" % timeout)
            if r.returncode != 0:
                notes.append("git pull 失败，按现状扫描：%s" % _git_err(r))
                meta["synced_at"] = ""
                return local, meta, notes
        synced_at = _now()
        meta = git_meta(local)
        meta["synced_at"] = synced_at
        notes.append(
            "已更新到 origin/%s（commit %s）"
            % (
                meta.get("repo_branch") or branch or "-",
                (meta.get("repo_commit") or "-")[:12],
            )
        )
        return local, meta, notes

    if not url:
        raise RuntimeError("仓库目录不存在且未配置 url：%s" % local)
    local.parent.mkdir(parents=True, exist_ok=True)
    cmd = ["clone", "--depth", "1"]
    if branch:
        cmd += ["--branch", branch, "--single-branch"]
    cmd += [url, str(local)]
    clone_timeout = max(int(timeout or 120), 300)
    try:
        r = _run_git(cmd, None, clone_timeout)
    except subprocess.TimeoutExpired:
        raise RuntimeError("git clone 超时（%ss）：%s" % (clone_timeout, url))
    if r.returncode != 0:
        raise RuntimeError("git clone 失败：%s" % _git_err(r))
    synced_at = _now()
    meta = git_meta(local)
    meta["synced_at"] = synced_at
    notes.append(
        "已克隆 %s -> %s（分支 %s，commit %s）"
        % (
            url,
            local,
            meta.get("repo_branch") or branch or "-",
            (meta.get("repo_commit") or "-")[:12],
        )
    )
    return local, meta, notes


# ------------------------- 对账 -------------------------


def _module_from_scope(scope):
    recs = kb.load_registry()
    rec = next((r for r in recs if r.get("id") == scope), None)
    if rec is None:
        raise SystemExit("未找到知识库 scope：%s（先 kb.py scopes 查看）" % scope)
    return str(rec.get("dir") or rec.get("id"))


def _detect_prefix(pages, scope, override):
    if override:
        return _norm_route(override).rstrip("/") or ("/" + scope)
    segs = {}
    for p in pages:
        pat = str(p.get("route_pattern") or "")
        if pat.startswith("/"):
            first = pat.strip("/").split("/")[0]
            if first and "{" not in first and ":" not in first:
                segs[first] = segs.get(first, 0) + 1
    if segs:
        best = max(segs.items(), key=lambda kv: kv[1])[0]
        return "/" + best
    return "/" + scope.lower()


def _in_scope(path, prefix):
    if not prefix or prefix == "/":
        return True
    p = _norm_route(path)
    return p == prefix or p.startswith(prefix.rstrip("/") + "/")


def _gen_page_id(prefix, path, existing):
    segs = [s for s in _norm_route(path).strip("/").split("/") if s]
    head = prefix.strip("/")
    if segs and head and segs[0].lower() == head.lower():
        segs = segs[1:]
    out = []
    for s in segs:
        s = s.lstrip(":").lower()
        s = re.sub(r"[^a-z0-9_-]+", "-", s).strip("-")
        if s:
            out.append(s)
    if not out:
        out = ["index"]
    base = ".".join([head.lower() or "page"] + out)
    if len(base) > 84:
        kept = []
        total = len(head) + 1
        for s in out:
            if total + len(s) + 1 > 84:
                break
            kept.append(s)
            total += len(s) + 1
        base = ".".join([head.lower() or "page"] + (kept or [out[0][:20]]))
    if not gl.PAGE_ID_RE.match(base):
        base = re.sub(r"[^a-z0-9._-]+", "-", base)
        base = re.sub(r"\.+", ".", base).strip(".-")
        if not gl.PAGE_ID_RE.match(base):
            base = "%s.page.%s" % (re.sub(r"[^a-z0-9]", "", head.lower()) or "mod", "x")
    candidate = base
    idx = 2
    while candidate in existing:
        candidate = "%s-%d" % (base, idx)
        idx += 1
    return candidate


def reconcile(data, scope, prefix_override=None, write=False):
    module = _module_from_scope(scope)
    if not gl.module_dir(module).exists():
        gl.ensure_module(module)
    pages = gl.load_table(module, "pages")
    entries = gl.load_table(module, "entries")
    existing_ids = {str(p.get("page_id")) for p in pages if isinstance(p, dict)}
    prefix = _detect_prefix(pages, scope, prefix_override)
    today = _today()
    routes = data.get("routes") or []
    in_routes = [r for r in routes if _in_scope(r["path"], prefix)]
    out_routes = [r for r in routes if not _in_scope(r["path"], prefix)]

    def graph_pattern(p):
        pp = str(p.get("route_pattern") or p.get("route") or "")
        pp = pp.replace("/index.html#", "")
        return _norm_pattern(pp)

    def page_for_route(route_path, exact_only=False):
        pat = _norm_pattern(route_path)
        for p in pages:
            if not isinstance(p, dict):
                continue
            if graph_pattern(p) == pat:
                return p
        if exact_only:
            return None
        # 宽松匹配：源码是带参路由（/a/{}/b），图谱写成具体样例路径（/a/123/b）
        segs = pat.strip("/").split("/")
        if "{}" not in segs:
            return None
        hits = []
        for p in pages:
            if not isinstance(p, dict):
                continue
            gsegs = graph_pattern(p).strip("/").split("/")
            if len(gsegs) != len(segs):
                continue
            if all(s == g or s == "{}" for s, g in zip(segs, gsegs)):
                hits.append(p)
        return hits[0] if len(hits) == 1 else None

    new_pages, title_changes, route_changes = [], [], []
    matched_ids = set()
    for r in in_routes:
        exact_pat = _norm_pattern(r["path"])
        page = page_for_route(r["path"], exact_only=True)
        if page is not None:
            matched_ids.add(page.get("page_id"))
            src_title = (r.get("title") or "").strip()
            old_title = str(page.get("title") or "").strip()
            if src_title and old_title and src_title != old_title:
                title_changes.append(
                    (page.get("page_id"), old_title, src_title, r["file"], r["line"])
                )
            continue
        loose = page_for_route(r["path"])
        if loose is not None:
            # 有参数路由：图谱用了具体样例路径，与源码参数化写法不一致（只提示，不自动改）
            matched_ids.add(loose.get("page_id"))
            route_changes.append(
                (
                    loose.get("page_id"),
                    graph_pattern(loose),
                    exact_pat,
                    r["file"],
                    r["line"],
                )
            )
            continue
        new_pages.append(r)

    graph_only = []
    for p in pages:
        if not isinstance(p, dict):
            continue
        if p.get("state") == "deprecated":
            continue
        if p.get("page_id") in matched_ids:
            continue
        graph_only.append(p)

    # 菜单入口
    menus = data.get("menus") or []
    existing_menu_edges = set()
    for e in entries:
        if isinstance(e, dict) and str(e.get("from") or "").startswith("menu:"):
            existing_menu_edges.add(e.get("to"))
    new_menu_edges = []
    menu_unmatched = []
    page_id_by_path = {}
    temp_ids = set(existing_ids)
    for r in new_pages:
        pid = _gen_page_id(prefix, r["path"], temp_ids)
        temp_ids.add(pid)
        page_id_by_path[r["path"]] = pid
    for m in menus:
        page = page_for_route(m["route"])
        pid = (
            page.get("page_id")
            if page
            else page_id_by_path.get(_norm_route(m["route"]))
        )
        if not pid:
            menu_unmatched.append(m)
            continue
        if pid in existing_menu_edges:
            continue
        if any(x["to"] == pid for x in new_menu_edges):
            continue
        new_menu_edges.append(
            {
                "from": "menu:" + (m.get("parent") or "前端菜单"),
                "to": pid,
                "kind": "menu",
                "condition": "前端菜单配置：%s" % m.get("text", ""),
                "status": "partial",
                "verified": today,
                "evidence": ["frontend:%s:%s" % (m.get("file", ""), m.get("line", 0))],
            }
        )

    # 打印报告
    print(
        "== 前端静态扫描对账（scope=%s / module=%s / 框架=%s）"
        % (scope, module, data.get("router"))
    )
    if data.get("repo_branch") or data.get("repo_commit"):
        print(
            "  代码版本：分支=%s commit=%s%s%s"
            % (
                data.get("repo_branch") or "-",
                (data.get("repo_commit") or "-")[:12],
                "（工作区有未提交改动）" if data.get("repo_dirty") else "",
                (" 同步于 " + data["synced_at"]) if data.get("synced_at") else "",
            )
        )
    print(
        "  仓库：%s  src=%s  路由文件 %d  路由 %d（模块前缀 %s 内 %d / 外 %d）  菜单 %d（来源：%s）"
        % (
            data.get("repo"),
            data.get("src"),
            len(data.get("route_files") or []),
            len(routes),
            prefix,
            len(in_routes),
            len(out_routes),
            len(menus),
            data.get("menu_source"),
        )
    )
    print("  [新增页面] %d" % len(new_pages))
    for r in new_pages[:60]:
        print(
            "    + %s  %s  %s（%s:%s）"
            % (
                page_id_by_path.get(r["path"]),
                r["path"],
                r.get("title") or "-",
                r["file"],
                r["line"],
            )
        )
    print("  [标题变化] %d（不自动改，确认后经 graphlib 更新）" % len(title_changes))
    for pid, old, new, f, l in title_changes[:30]:
        print("    ~ %s  图谱=「%s」 源码=「%s」（%s:%s）" % (pid, old, new, f, l))
    print("  [路由差异] %d" % len(route_changes))
    for pid, old, new, f, l in route_changes[:30]:
        print("    ~ %s  图谱=%s 源码=%s（%s:%s）" % (pid, old, new, f, l))
    print("  [图谱有但源码无] %d（仅列为 deprecated 候选，不自动删）" % len(graph_only))
    for p in graph_only[:40]:
        print(
            "    ? %s  %s  route=%s"
            % (
                p.get("page_id"),
                p.get("title"),
                p.get("route_pattern") or p.get("route"),
            )
        )
    print("  [新增菜单入口边] %d" % len(new_menu_edges))
    for e in new_menu_edges[:40]:
        print("    + %s -> %s（%s）" % (e["from"], e["to"], e["condition"]))
    if menu_unmatched:
        print("  [菜单项未匹配到路由/页面] %d" % len(menu_unmatched))
        for m in menu_unmatched[:20]:
            print("    ? %s -> %s" % (m.get("text"), m.get("route")))
    if out_routes:
        print("  [模块前缀外路由（不入库）] %d" % len(out_routes))
        for r in out_routes[:20]:
            print("    - %s  %s" % (r["path"], r.get("title") or "-"))
    unrouted = data.get("views_unrouted") or []
    print("  [未挂载视图文件] %d" % len(unrouted))
    for v in unrouted[:30]:
        print("    ? %s" % v)
    for w in data.get("warnings") or []:
        print("  [提示] %s" % w)

    if not write:
        print("  （未写入；加 --write 将新增页面标 partial 并写入图谱）")
        return 0

    added_pages = 0
    for r in new_pages:
        pid = page_id_by_path[r["path"]]
        roles = r.get("roles") or []
        visibility = (
            "hidden" if r.get("hidden") else ("role_restricted" if roles else "unknown")
        )
        page = {
            "page_id": pid,
            "title": r.get("title") or r.get("name") or r["path"],
            "route": r.get("route") or ("/index.html#" + r["path"]),
            "route_pattern": r["path"],
            "env": ["uat", "sit"],
            "area": "前端扫描待归类",
            "visibility": visibility,
            "state": "active",
            "status": "partial",
            "verified": today,
            "evidence": ["frontend:%s:%s" % (r.get("file", ""), r.get("line", 0))],
        }
        if r.get("roles"):
            page["roles"] = r["roles"]
        pages.append(page)
        added_pages += 1

    backup_pages = gl.load_table(module, "pages")
    backup_entries = gl.load_table(module, "entries")
    if added_pages:
        gl.save_table(module, "pages", pages)
    if new_menu_edges:
        gl.save_table(module, "entries", entries + new_menu_edges)
    errors, _warnings, _stats = gl.validate_module(module, days=30)
    if errors:
        gl.save_table(module, "pages", backup_pages)
        gl.save_table(module, "entries", backup_entries)
        gl.render_module(module)
        gl.render_root_index()
        print("  [回滚] 写入后校验失败，已恢复原图谱：")
        for e in errors[:20]:
            print("    [错误] %s" % e)
        return 1
    gl.render_module(module)
    gl.render_root_index()
    print(
        "  已写入：新增页面 %d（status=partial）｜ 新增菜单入口边 %d ｜ 视图与索引已刷新"
        % (added_pages, len(new_menu_edges))
    )
    print(
        "  下一步：用 explore.py / 用例脚本核对关键页面后执行 graphlib.py verify <id> --evidence ..."
    )
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="前端仓库静态扫描：路由/菜单/未挂载视图 → testassets 图谱对账"
    )
    parser.add_argument(
        "--repo",
        default=None,
        help="前端仓库地址（URL/git@/本地目录）；优先于 config/codescan.yaml",
    )
    parser.add_argument(
        "--branch", default=None, help="扫描分支（覆盖 config/codescan.yaml 的 branch）"
    )
    parser.add_argument(
        "--src", default=None, help="源码子目录（默认取配置或 src；自动回退）"
    )
    parser.add_argument(
        "--scope",
        default=None,
        help="知识库 scope（默认配置默认库），映射到同名图谱模块",
    )
    parser.add_argument(
        "--prefix",
        default=None,
        help="模块路由前缀（默认取配置或图谱已有页面首段，如 /contract）",
    )
    parser.add_argument(
        "--out", default=None, help="扫描 JSON 输出路径（默认 Log/frontscan/<日期>/）"
    )
    parser.add_argument(
        "--write", action="store_true", help="把新增页面（partial）与菜单入口边写入图谱"
    )
    parser.add_argument(
        "--no-pull",
        action="store_true",
        help="不执行 git fetch/clone，直接扫描本地已有目录",
    )
    parser.add_argument(
        "--fetch-timeout", type=int, default=120, help="git 操作超时秒数（默认 120）"
    )
    parser.add_argument("--no-save-json", action="store_true", help="不保存中间 JSON")
    args = parser.parse_args(argv)

    try:
        kb.set_scope(args.scope)
        scope = kb.current_scope().get("id")
    except SystemExit as exc:
        print(str(exc))
        return 2

    cfg, cfg_err = load_codescan_config()
    if cfg_err:
        print("[提示] %s" % cfg_err)
    target = resolve_target(cfg, scope, args)
    if target is None:
        print(
            "未处理：未提供 --repo，且 %s 未配置 scope=%s 的前端仓库；跳过。"
            % (CODESCAN_REL.as_posix(), scope)
        )
        print(
            "  用法：python WebTools/common/frontscan.py --repo <URL或本地目录> --scope %s [--write]"
            % scope
        )
        print("  或在 config/codescan.yaml 配置 repos + targets.%s 后重跑。" % scope)
        return 0

    print(
        "目标来源：%s｜仓库=%s｜分支=%s｜前缀=%s"
        % (
            target["source"],
            target.get("url") or target.get("path") or "-",
            target.get("branch") or "（默认分支/当前分支）",
            target.get("prefix") or "（自动推断）",
        )
    )
    try:
        repo, meta, notes = prepare_repo(
            target, pull=not args.no_pull, timeout=args.fetch_timeout
        )
    except RuntimeError as exc:
        print("[错误] %s" % exc)
        return 2
    for note in notes:
        print("  [仓库] %s" % note)

    data = scan_repo(repo, target.get("src") or "src", meta=meta)
    if not args.no_save_json:
        if args.out:
            out_path = Path(args.out)
        else:
            safe = re.sub(r"[^A-Za-z0-9._-]+", "_", data.get("repo_name") or "repo")
            out_path = (
                project_root()
                / "Log"
                / "frontscan"
                / datetime.now().strftime("%Y%m%d")
                / ("%s-routes.json" % safe)
            )
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(
            json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print("扫描产物：%s" % out_path)
    rc = reconcile(data, scope, prefix_override=target.get("prefix"), write=args.write)
    return rc


if __name__ == "__main__":
    sys.exit(main())
