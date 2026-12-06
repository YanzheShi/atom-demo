"""端到端验附件链路：建会话 → 上传截图 → 带附件发一轮 → 看模型是否真调了 view_image。"""

import json
import sys
import time
from pathlib import Path

import requests

BASE = "http://127.0.0.1:8000"
SHOT = Path(__file__).resolve().parent.parent / "docs" / "screenshot-ide-tree.png"

sid = requests.post(f"{BASE}/api/sessions", json={"title": "附件测试"}).json()["id"]
print("sid:", sid)

with SHOT.open("rb") as fh:
    up = requests.post(f"{BASE}/api/sessions/{sid}/uploads",
                       files=[("files", (SHOT.name, fh, "image/png"))]).json()
print("upload:", json.dumps(up, ensure_ascii=False))
att = up["uploads"]

prompt = "参考我上传的这张截图里的三栏布局，做一个数据看板页面：左侧导航、中间图表卡片、右侧统计列表。"
requests.post(f"{BASE}/api/sessions/{sid}/turns",
              json={"prompt": prompt, "attachments": att})

t0 = time.time()
last = ""
while time.time() - t0 < 180:
    d = requests.get(f"{BASE}/api/sessions/{sid}").json()
    turns = d.get("turns") or []
    st = turns[-1].get("status") if turns else "?"
    if st != last:
        print(f"[{time.time()-t0:5.1f}s] status={st} version={turns[-1].get('version') if turns else 0}")
        last = st
    if st in ("done", "failed"):
        print("error:", turns[-1].get("error"))
        break
    time.sleep(2)

ev = Path(__file__).resolve().parent.parent / "data" / "sessions" / sid / "turns" / "001.events.jsonl"
tools = []
if ev.exists():
    for line in ev.read_text(encoding="utf-8").splitlines():
        try:
            e = json.loads(line)
        except Exception:
            continue
        if e.get("name") in ("view_image", "read_file", "write_file", "edit_file"):
            tools.append(e.get("name"))
print("tools:", tools)
print("view_image called:", tools.count("view_image"))
print("session url:", f"{BASE}/?sid={sid}")
