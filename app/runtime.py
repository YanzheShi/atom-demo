"""产物可用的运行时清单。

一处声明（`web/vendor/manifest.json`），三处共用：
- 托管端 `/assets/{name}` 的白名单与 Content-Type
- 生成时注入给模型的「你只能用这些」提示
- 生成后的静态检查（用了某个框架却没引入本地文件 → 报错）

加一个库的正确姿势：文件丢进 `web/vendor/`，在 manifest 的 `assets` 里登记，
再在 `frameworks` 里写清怎么用。不需要改任何 Python 代码。
"""

from __future__ import annotations

import json
from pathlib import Path

VENDOR = Path(__file__).resolve().parent.parent / "web" / "vendor"
MANIFEST = VENDOR / "manifest.json"

_FALLBACK = {
    "assets": {
        "react.production.min.js": "text/javascript; charset=utf-8",
        "react-dom.production.min.js": "text/javascript; charset=utf-8",
    },
    "frameworks": [],
}


def manifest() -> dict:
    try:
        data = json.loads(MANIFEST.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("assets"), dict) and data["assets"]:
            return data
    except Exception:
        pass
    return _FALLBACK


def assets() -> dict[str, str]:
    """文件名 → Content-Type。"""
    return {str(k): str(v) for k, v in manifest().get("assets", {}).items()}


def frameworks() -> list[dict]:
    items = manifest().get("frameworks", [])
    return [x for x in items if isinstance(x, dict) and x.get("scripts")]


def asset_path(name: str) -> Path:
    return VENDOR / name


def prompt_block() -> str:
    """塞进任务提示词的一段话：能用的都列出来，清单外的明说做不到。"""
    rows = []
    for i, fw in enumerate(frameworks(), 1):
        tags = "".join(f'<script src="/assets/{s}"></script>' for s in fw["scripts"])
        rows.append(f"{i}. {fw.get('label') or fw.get('key')}：{tags}\n   {fw.get('howto', '')}".rstrip())
    if not rows:
        return (
            "\n\n【可用运行时】当前环境没有内置任何前端框架，请用原生 JS 实现，"
            "不要引用任何 CDN。"
        )
    return (
        "\n\n【当前环境内置的前端运行时（同源 /assets，直接用，禁止引 CDN）】\n"
        + "\n".join(rows)
        + "\n清单里没有的框架或库，一律不要引外链。用户点名要清单外的技术栈时，"
          "就用原生 JS 实现，并在 stop 的 reason 里注明「当前环境未内置 X」。"
    )


def capabilities() -> dict:
    """给前端和调试用的能力快照。"""
    return {
        "assets": assets(),
        "frameworks": [
            {"key": f.get("key"), "label": f.get("label"),
             "scripts": f.get("scripts", []), "howto": f.get("howto", "")}
            for f in frameworks()
        ],
    }
