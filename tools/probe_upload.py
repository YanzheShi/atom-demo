"""绕过 Web 直接跑一次 run_turn，把事件实时打出来，定位卡在哪一步。"""

import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import sessions, store

SID = sys.argv[1] if len(sys.argv) > 1 else None
prompt = "参考上传的截图，做一个数据看板：左侧导航、中间图表卡、右侧统计列表。"
att = None
if SID:
    meta = store.get_meta(SID)
    files = sorted(store.upload_dir(SID).glob("*"))
    att = [{"name": f.name.split("-", 1)[1], "file": f.name, "path": str(f.resolve()),
            "size": f.stat().st_size, "kind": "image"} for f in files]
else:
    meta = store.create_session("probe-upload")
    SID = meta["id"]

t0 = time.time()


def emit(e):
    print(f"[{time.time()-t0:6.1f}s] {e.get('type')} {e.get('stage') or e.get('name') or ''} "
          f"{e.get('state') or ''} {str(e.get('text') or '')[:40]}", flush=True)


th = threading.Thread(target=sessions.run_turn, args=(SID, 1, prompt, emit, att))
th.start()
th.join(timeout=float(sys.argv[2]) if len(sys.argv) > 2 else 120)
print("alive:", th.is_alive(), "sid:", SID)
