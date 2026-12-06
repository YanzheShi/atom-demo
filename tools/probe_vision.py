"""探测 agnes-3.0-flash 是否支持图片输入（决定上传附件能否走"模型直接看图"）。

密钥从环境变量读，不写死在仓库里：
    ATOMS_API_KEY=sk-xxx python tools/probe_vision.py
"""

import base64
import io
import os
import sys
from pathlib import Path

import requests
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
BASE = os.environ.get("ATOMS_BASE_URL", "https://api.agnes-ai.cn/v1")
KEY = os.environ.get("ATOMS_API_KEY", "")
if not KEY:
    sys.exit("缺少环境变量 ATOMS_API_KEY")

# 造一张只有模型真看了才知道的图：橙色底 + 白字 "ATOMS 7391"
img = Image.new("RGB", (480, 240), (232, 131, 79))
d = ImageDraw.Draw(img)
d.text((60, 100), "ATOMS 7391", fill=(255, 255, 255))
buf = io.BytesIO()
img.save(buf, format="PNG")
b64 = base64.b64encode(buf.getvalue()).decode()

payload = {
    "model": "agnes-3.0-flash",
    "max_tokens": 200,
    "messages": [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "这张图背景是什么颜色？图上写了什么字？只回答这两点。"},
                {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}},
            ],
        }
    ],
}

r = requests.post(f"{BASE}/chat/completions", json=payload, headers={"Authorization": f"Bearer {KEY}"}, timeout=60)
print("status:", r.status_code)
if r.status_code == 200:
    print("reply:", r.json()["choices"][0]["message"]["content"])
else:
    print(r.text[:600])
