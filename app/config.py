"""全局设置。必须在任何 skill_engine import 之前被导入。"""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

# 让 skill_engine.config 读到本项目自己的 config.yml（而不是 vendor 里那份）
os.environ.setdefault("SKILL_ENGINE_CONFIG_YAML", str(ROOT / "config.yml"))

DATA = ROOT / "data"
SESSIONS = DATA / "sessions"
SKILLS = ROOT / "skills"
WEB = ROOT / "web"

MAIN_PORT = int(os.getenv("ATOMS_MAIN_PORT", "8000"))
PREVIEW_PORT = int(os.getenv("ATOMS_PREVIEW_PORT", "8001"))
PREVIEW_HOST = os.getenv("ATOMS_PREVIEW_HOST", "127.0.0.1")
# 监听地址：本地默认只回环，服务器上设 0.0.0.0（前面挂 nginx 时也可以只回环）
BIND_HOST = os.getenv("ATOMS_BIND_HOST", "127.0.0.1")

# 单端口模式：产量托管路由直接挂到主应用上（部署到云 / 单端口 PaaS 时开）。
# 关掉时 PREVIEW_BASE 是 :8001 的绝对地址（本地双端口调试用）。
SINGLE_PORT = os.getenv("ATOMS_SINGLE_PORT", "0") == "1"
PREVIEW_BASE = "" if SINGLE_PORT else f"http://{PREVIEW_HOST}:{PREVIEW_PORT}"

MAIN_PORT_FALLBACK = int(os.getenv("ATOMS_MAIN_PORT_FALLBACK", "8010"))

# 编码主模型：agnes-3.0-flash（config.yml 里的 secondary profile）
# 注：deepseek-v4-flash / glm-5.2 当前账号返回 400 no available model instance，不可用。
CODE_MODEL = os.getenv("ATOMS_CODE_MODEL", "secondary")
FAST_MODEL = os.getenv("ATOMS_FAST_MODEL", "secondary")

MAX_ITERS = int(os.getenv("ATOMS_MAX_ITERS", "30"))
CMD_TIMEOUT = int(os.getenv("ATOMS_CMD_TIMEOUT", "120"))

PRESET_PROMPTS = [
    "做一个计算器，支持四则运算、百分比、正负号切换和退格，深色主题",
    "做一个待办事项清单网页，可以添加、勾选完成、删除，刷新后数据还在",
    "做一个 SaaS 产品落地页，含导航、Hero、三个特性卡片和页脚",
]
