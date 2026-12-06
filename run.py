r"""一条命令起服务。

本地（默认）：主应用 :8000 + 产物托管 :8001，两个端口
    .\.venv\Scripts\python.exe run.py

单端口部署（云服务器 / PaaS，只有一个对外端口）：
    ATOMS_SINGLE_PORT=1 ATOMS_BIND_HOST=0.0.0.0 .venv/bin/python run.py
"""

import threading

import uvicorn

from app import config
from app.main import app as main_app
from app.preview_server import app as preview_app


def _serve(app, port: int, name: str) -> None:
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


def main() -> None:
    config.DATA.mkdir(parents=True, exist_ok=True)
    config.SESSIONS.mkdir(parents=True, exist_ok=True)

    if not config.SINGLE_PORT:
        t = threading.Thread(target=_serve, args=(preview_app, config.PREVIEW_PORT, "preview"),
                             daemon=True, name="preview")
        t.start()
        print(f"  产物托管  {config.PREVIEW_BASE}")
    else:
        print("  单端口模式：预览 / 发布 / 托管数据 都走主应用")

    print(f"  主应用    http://{config.BIND_HOST}:{config.MAIN_PORT}")
    print(f"  编码模型  {config.CODE_MODEL}")
    uvicorn.run(main_app, host=config.BIND_HOST, port=config.MAIN_PORT, log_level="info")


if __name__ == "__main__":
    main()
