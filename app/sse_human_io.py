"""核心接缝：把引擎打到终端上的动作，转成结构化事件推给 Web。

引擎在 ToolDispatchRunner.run() 内部把 emit_* 全部打给 self.human_io，
这是唯一不用改 skill_engine 源码就能拿到全过程的钩子。
"""

import time

from skill_engine.execution.human_io import HumanIO

MAX_TEXT = 600


class SseHumanIO(HumanIO):
    def __init__(self, emit, turn_no: int = 0):
        self._emit = emit          # 调用方注入：loop.call_soon_threadsafe(bus.publish, evt)
        self._turn = turn_no
        self._t0 = time.time()

    # ---- 内部 ----
    def _push(self, type_, **payload):
        evt = {
            "type": type_,
            "turn": self._turn,
            "ts": time.time(),
            "elapsed_ms": int((time.time() - self._t0) * 1000),
        }
        evt.update(payload)
        try:
            self._emit(evt)
        except Exception:          # 事件通道故障绝不能拖死 agent
            pass

    def _cut(self, s, n=MAX_TEXT):
        s = str(s).replace("\r", "")
        return s if len(s) <= n else s[:n] + "…"

    # ---- 引擎回调 ----
    def emit_tool(self, label, detail=""):
        self._push("tool", name=str(label), args=self._cut(detail, 300))

    def emit_result(self, out, max_lines=2):
        self._push("tool_result", text=self._cut(out))

    def emit_thinking(self, text, max_lines=40):
        self._push("thinking", text=self._cut(text, 800))

    def emit_command(self, cmd):
        self._push("command", cmd=self._cut(cmd, 300))

    def emit_header(self, title):
        self._push("header", title=str(title))

    def emit(self, text, label="[AI] "):
        self._push("text", text=self._cut(text))

    # ---- 阻塞式交互：Web 端不能真等 ----
    def read(self, prompt=None):
        return "（用户没有实时回复。请自行判断并继续推进，不要重复提问。）"

    def set_verbose(self, verbose):
        pass

    def set_plain_text(self, plain_text):
        pass

    def set_tracer(self, tracer):
        pass
