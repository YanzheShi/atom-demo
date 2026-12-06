import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config, engine
from app.sse_human_io import SseHumanIO

work = config.DATA / "_probe"
work.mkdir(parents=True, exist_ok=True)


def emit(e):
    t = e.get("type")
    extra = e.get("name") or e.get("text") or e.get("title") or ""
    print(f"EVT {t} {str(extra)[:120]}", flush=True)


hio = SseHumanIO(emit, 1)
res = engine.get().run_skill(engine.DEFAULT_SKILL, "做一个计算器，深色主题",
                             workdir=work, hio=hio, max_iters=5)
print("STOPPED:", res.stopped_by)
print("OUTPUT:", res.output[:3000])
print("FILES:", res.files)
