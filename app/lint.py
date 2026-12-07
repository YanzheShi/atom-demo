"""产物静态检查：在打开预览之前，拦住"生成了但一打开就白屏"的几类错误。

检查项全部是确定性的，不依赖模型自述：
1. 三件套是否齐全
2. index.html 里有没有外链资源（预览 CSP 只允许同源，外链必被拦）
3. app.js 用了 React，但页面没有本地引入
4. app.js 语法（有 node 才跑，没有就跳过）
5. 只写 localStorage、没走托管存储

这个模块只产出结论，不做修改——修不修交给用户点"让 AI 修"。
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

from . import runtime

FILES = ("index.html", "style.css", "app.js")

_TAG_RE = re.compile(r"<(?:script|link|img|iframe)\b[^>]*>", re.I)
_ATTR_RE = re.compile(r'(?:src|href)\s*=\s*["\']([^"\']+)["\']', re.I)
_EXTERNAL_RE = re.compile(r"^https?://", re.I)
ESM_RE = re.compile(r"^\s*(?:import|export)\s", re.M)


def _read(p: Path) -> str:
    try:
        return p.read_text(encoding="utf-8", errors="replace")
    except Exception:
        return ""


def _cut(s: str, n: int = 120) -> str:
    s = " ".join(str(s).split())
    return s if len(s) <= n else s[: n - 1] + "…"


def external_urls(html: str) -> list[str]:
    """html 里所有外链的 src / href，去重保序。"""
    out: list[str] = []
    for tag in _TAG_RE.findall(html):
        for url in _ATTR_RE.findall(tag):
            url = url.strip()
            if _EXTERNAL_RE.match(url):
                out.append(url)
    return list(dict.fromkeys(out))


def check(vdir: Path) -> list[dict]:
    """检查一个版本目录，返回问题列表（可能为空）。"""
    vdir = Path(vdir)
    issues: list[dict] = []
    html = _read(vdir / "index.html")
    js = _read(vdir / "app.js")

    for name in FILES:
        if not (vdir / name).exists():
            issues.append({
                "level": "error", "code": "missing-file",
                "msg": f"缺少 {name}",
                "hint": "契约要求 index.html / style.css / app.js 三个文件都在",
            })

    for url in external_urls(html):
        issues.append({
            "level": "error", "code": "external-resource",
            "msg": f"外链资源会被预览拦截：{_cut(url, 80)}",
            "hint": "改成本地文件；要用 React 就引 /assets/react.production.min.js",
        })

    for fw in runtime.frameworks():
        detect = [d for d in (fw.get("detect") or []) if d]
        if not detect or not any(d in js for d in detect):
            continue
        scripts = fw.get("scripts") or []
        missing = [s for s in scripts if s not in html]
        if missing:
            tags = "".join(f'<script src="/assets/{s}"></script>' for s in scripts)
            issues.append({
                "level": "error", "code": f"{fw.get('key', 'runtime')}-missing",
                "msg": f"用了 {fw.get('label') or fw.get('key')}，但页面没有引入本地运行时"
                       f"（缺 {', '.join(missing)}）",
                "hint": f"{tags}；{fw.get('howto', '')}".strip("；"),
            })

    node = shutil.which("node")
    if node and js and not ESM_RE.search(js):
        try:
            proc = subprocess.run([node, "--check", str(vdir / "app.js")],
                                  capture_output=True, text=True, timeout=20)
            if proc.returncode != 0:
                tail = [x for x in (proc.stderr or "").strip().splitlines() if x.strip()]
                detail = tail[-1] if tail else f"exit {proc.returncode}"
                issues.append({
                    "level": "error", "code": "js-syntax",
                    "msg": f"app.js 语法错误：{_cut(detail, 100)}",
                    "hint": "先把语法修好，再谈功能",
                })
        except Exception:
            pass

    if "localStorage" in js and "__ATOMS__" not in js:
        issues.append({
            "level": "warn", "code": "no-host-storage",
            "msg": "只用了 localStorage，没有走服务端托管存储",
            "hint": "契约要求优先用 window.__ATOMS__.api('集合名')，刷新后数据才在服务端",
        })

    return issues


def errors(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i.get("level") == "error"]


def headline(issues: list[dict]) -> str:
    """一句话摘要，给前端红条用；没有 error 时返回空串。"""
    errs = errors(issues)
    if not errs:
        return ""
    more = f"（另有 {len(errs) - 1} 条）" if len(errs) > 1 else ""
    return f"静态检查未通过：{errs[0]['msg']}{more}"


def to_prompt(issues: list[dict]) -> str:
    """把问题拼成下一轮的输入，直接发给模型。"""
    lines = [
        f"- {i['msg']}；{i.get('hint', '')}".rstrip("；")
        for i in issues if i.get("level") == "error"
    ]
    if not lines:
        return ""
    return ("上一版产物没通过静态检查，打开会白屏或缺文件，请逐条修掉；"
            "只改必要的地方，不要更换技术栈：\n" + "\n".join(lines))
