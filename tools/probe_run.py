import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config, agent
from app.sse_human_io import SseHumanIO

work = config.DATA / "_probe"
work.mkdir(parents=True, exist_ok=True)


def emit(e):
    t = e.get("type")
    extra = e.get("name") or e.get("text") or e.get("title") or ""
    print(f"EVT {t} {str(extra)[:120]}", flush=True)


hio = SseHumanIO(emit, 1)
runner = agent.build_runner(work, hio)

from skill_engine.models import MatchResult

task = "做一个计算器，深色主题"
mr = MatchResult(skill=agent.load_skill(), score=1.0, method="name",
                 arguments={"$ARGUMENTS": task, "$0": task})
res = runner.run(mr, agent.code_llm(), max_iterations=5, session_mode=True)
print("STOPPED:", res.get("stopped_by"))
print("OUTPUT:", (res.get("output") or "")[:3000])
print("FILES:", res.ctx.get("files_created"))
