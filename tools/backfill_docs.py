"""给已有版本补一份 docs/DESIGN.md（让代码面板有真实目录结构）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import datetime as dt

from app import config, store

for meta in store.list_sessions():
    sid = meta["id"]
    for turn in store.list_turns(sid):
        v = turn.get("version") or 0
        if not v:
            continue
        st = turn.get("stages") or {}
        analysis = (st.get("analyze") or {}).get("text", "")
        plan = (st.get("plan") or {}).get("text", "")
        doc = (
            f"# 需求：{(turn.get('prompt') or '').strip()[:60]}\n\n"
            f"> 版本 v{v} · {dt.datetime.now().strftime('%Y-%m-%d %H:%M')} · 模型 {config.CODE_MODEL}\n\n"
            f"## 需求分析\n\n{analysis}\n\n"
            f"## 方案规划\n\n{plan}\n\n"
            f"## 产物\n\n"
            f"- `index.html` —— 结构与内容\n"
            f"- `style.css` —— 样式\n"
            f"- `app.js` —— 交互逻辑\n"
        )
        store.write_version_file(sid, v, "docs/DESIGN.md", doc)
        print(f"{sid} v{v} -> docs/DESIGN.md")
