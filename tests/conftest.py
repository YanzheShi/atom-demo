"""测试夹具：把数据目录重定向到临时目录，绝不碰真实的 data/。

设计约束：
- 只测「不需要模型」的部分。真实生成链路（sessions.run_turn → 引擎 → LLM）
  一次要 40–70 秒且输出不确定，放进单测等于在测模型，不划算。
- 每个用例一个 tmp 数据目录，跑完即扔，用例之间没有顺序依赖。
"""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import config  # noqa: E402


@pytest.fixture()
def data_dir(tmp_path, monkeypatch):
    """把 config.DATA / config.SESSIONS 指到 tmp，并清空事件总线。"""
    data = tmp_path / "data"
    sessions_dir = data / "sessions"
    sessions_dir.mkdir(parents=True)

    monkeypatch.setattr(config, "DATA", data)
    monkeypatch.setattr(config, "SESSIONS", sessions_dir)

    from app import main

    main.BUSES.clear()
    return data


@pytest.fixture()
def client(data_dir):
    """主应用 :8000 的测试客户端。"""
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c


@pytest.fixture()
def preview_client(data_dir):
    """产物托管路由（本地双端口下它单独跑在 :8001）的测试客户端。"""
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.preview_server import router

    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as c:
        yield c


@pytest.fixture()
def made_site():
    """造一个可发布的会话：meta + app/index.html + versions/v1。

    返回 (sid, version)。用真实的 snapshot 路径，不用手写目录，
    这样快照逻辑本身也被覆盖到。
    """

    def _make(html: str = None, title: str = "测试站点"):
        from app import store

        meta = store.create_session(title)
        sid = meta["id"]
        html = html or (
            "<!doctype html><html><head><title>t</title></head>"
            "<body><h1>hello</h1></body></html>"
        )
        (store.app_dir(sid) / "index.html").write_text(html, encoding="utf-8")
        (store.app_dir(sid) / "style.css").write_text("body{color:#fff}", encoding="utf-8")
        v = store.snapshot_version(sid, 1)
        return sid, v

    return _make
