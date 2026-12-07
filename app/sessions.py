"""一次 turn 的编排：预分析 → agent loop → 版本落盘 → 等浏览器回报渲染。

全程同步（线程里跑），事件通过 emit 回调跨回 event loop。
"""

import re
import threading
import time
import traceback

from . import config, engine, lint, runtime, store
from .sse_human_io import SseHumanIO

ANALYZE_SYS = """你是资深前端产品设计师。用户会用一句话描述想要的网页，你要在动手写代码前，先给出两段说明。

严格按下面格式输出，不要输出任何其他内容。每段控制在 2 句话、80 字以内，不要分点，不要空行。

【需求分析】
（这个页面解决什么问题、核心功能有哪些）

【方案规划】
（页面怎么分区块、什么布局、配色与视觉风格）"""

REF_SYS = """你是资深前端产品设计师。用户上传了参考截图，你要让另一个只会写代码、看不到图的工程师，
仅凭你的文字就能还原这张图的界面。

严格按下面格式输出，不要输出任何其他内容，总共不超过 150 字，不要分点：
【参考图解析】
（整体布局几栏、各区域放什么；主色与背景色；关键组件的形状与层级）"""


def _image_data_url(path: str) -> str | None:
    """图片压到长边 1568 + JPEG q85，再转 data URL。控制 token，也避开供应商拒绝公网 URL 的问题。"""
    try:
        import base64
        import io

        from PIL import Image

        im = Image.open(path).convert("RGB")
        if max(im.size) > 1568:
            im.thumbnail((1568, 1568))
        buf = io.BytesIO()
        im.save(buf, format="JPEG", quality=85)
        return "data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception:
        return None


def _parse_sections(text: str) -> tuple[str, str]:
    def grab(tag: str, nxt: str | None) -> str:
        if nxt:
            m = re.search(rf"【{tag}】\s*(.*?)【{nxt}】", text, re.S)
        else:
            m = re.search(rf"【{tag}】\s*(.*)$", text, re.S)
        return m.group(1).strip() if m else ""

    analysis = grab("需求分析", "方案规划")
    plan = grab("方案规划", None)
    if not analysis and not plan:
        analysis = text.strip()[:500]
        plan = "沿用单页结构，先搭可运行骨架再补视觉细节。"
    return analysis, plan


def _parse_ref(text: str) -> str:
    m = re.search(r"【参考图解析】\s*(.*)$", text, re.S)
    return m.group(1).strip() if m else ""


def analyze_image(paths: list[str]) -> str:
    """让视觉模型把参考图读成文字。返回空串表示没图或失败——绝不阻断主流程。"""
    urls = [u for u in (_image_data_url(p) for p in paths) if u]
    if not urls:
        return ""
    try:
        text = engine.get().chat_vision(REF_SYS, "请按格式解析这张参考图。", urls,
                                        max_tokens=400)
        return _parse_ref(text)
    except Exception:
        return ""


def pre_analyze(prompt: str, has_site: bool) -> tuple[str, str]:
    """一次便宜的预调用，拿到两段真实文本。失败不阻断主流程。"""
    ctx = "当前站点已有一版实现，用户这次是在提修改意见。" if has_site else "这是一个从零开始的新页面。"
    try:
        text = engine.get().chat(
            [("system", ANALYZE_SYS), ("human", f"{ctx}\n用户需求：{prompt}")],
            max_tokens=500,          # 预调用只写两句话，别让它长篇大论
        )
        return _parse_sections(text)
    except Exception:
        return (
            f"用户希望得到一个网页：{prompt}。",
            "先确认页面结构，再落实交互与视觉样式。",
        )


def _recap(sid: str, n: int) -> list[str]:
    prev = [t for t in store.list_turns(sid) if t["n"] < n and t.get("status") == "done"]
    return [t["prompt"] for t in prev][-3:]


def build_task_prompt(sid: str, n: int, prompt: str, has_site: bool,
                      attachments: list[dict] | None = None, ref: str = "") -> str:
    att_block = ""
    if attachments:
        rows = []
        for a in attachments:
            kind = "图片" if a.get("kind") == "image" else "文本"
            rows.append(f"- {a.get('name')}（{kind}，{a.get('size', 0)} 字节）绝对路径：{a.get('path')}")
        att_block = "\n\n【用户本轮上传的附件】\n" + "\n".join(rows)
        if ref:
            att_block += (
                "\n\n【参考图解析（视觉模型已看过这张图，据此还原布局与配色）】\n" + ref +
                "\n上面这段就是图里的真实内容，直接照着实现；只有细节拿不准时才用 view_image 打开原图复核。"
            )
        else:
            att_block += (
                "\n动手之前必须先用 view_image 打开图片 / 用 read_file 读取文本，看清里面到底是什么，"
                "再据此设计；不要凭空猜测附件内容。"
            )

    if not has_site:
        return prompt + att_block
    history = _recap(sid, n)
    hist = ""
    if history:
        hist = "\n早前几轮的需求（仅作上下文，不要重新实现）：\n" + "\n".join(f"- {h}" for h in history)
    return (
        f"当前 working_root 下已经有可运行的一版实现（index.html 等文件）。\n"
        f"本次是增量修改，用户的新要求是：\n{prompt}\n"
        f"{hist}{att_block}\n"
        f"请先 read_file 读取现有 index.html 看清当前实现，再用 edit_file 做局部修改。"
        f"除非用户要求整体换风格，否则不要重写整个文件。"
    )


def _result_ok(text: str) -> bool:
    if not text:
        return True
    if re.search(r"REJECTED|Traceback|错误", text):
        return False
    m = re.search(r"exit_code:\s*(-?\d+)", text)
    if m:
        return int(m.group(1)) == 0
    return True


class Timeline:
    """把引擎事件流压成「叙述 + 工具调用」的时间线。

    引擎会先连发多个 ``tool``、再连发 ``tool_result``（且 label 里带着参数名，
    形如 ``read_file index.html``），所以工具调用必须按先进先出配对，
    不能只认最后一个 —— 这里踩过一次坑，所以单独抽出来测。
    """

    MAX_ITEMS = 120
    MAX_RESULT = 600
    MAX_SAY = 800
    MAX_SAY_MERGE = 1200

    def __init__(self) -> None:
        self.items: list[dict] = []
        self._pending: list[dict] = []

    def feed(self, evt: dict) -> None:
        typ = evt.get("type")
        if typ == "tool":
            parts = str(evt.get("name", "")).split(None, 1)
            name = parts[0] if parts else ""
            rest = parts[1] if len(parts) > 1 else ""
            args = (rest + " " + str(evt.get("args", ""))).strip()
            rec = {"k": "call", "name": name, "args": args,
                   "r": "", "ts": evt.get("ts"), "ms": None, "ok": True}
            self.items.append(rec)
            self._pending.append(rec)
        elif typ == "tool_result" and self._pending:
            rec = self._pending.pop(0)
            txt = (evt.get("text") or "")[:self.MAX_RESULT]
            rec["r"] = txt
            if evt.get("ts") and rec.get("ts"):
                rec["ms"] = max(0, int((evt["ts"] - rec["ts"]) * 1000))
            rec["ok"] = _result_ok(txt)
        elif typ in ("thinking", "text"):
            txt = (evt.get("text") or "").strip()
            if not txt:
                return
            if self.items and self.items[-1].get("k") == "say":
                last = self.items[-1]
                last["t"] = (last["t"] + "\n" + txt)[:self.MAX_SAY_MERGE]
            else:
                self.items.append({"k": "say", "t": txt[:self.MAX_SAY]})

    def tail(self, n: int | None = None) -> list[dict]:
        return self.items[-(n or self.MAX_ITEMS):]


def _preview_hint(sid: str) -> str:
    """改版轮把上一版的真实预览地址写进任务：模型能截图自查，而不是靠猜。"""
    try:
        cur = int((store.get_meta(sid) or {}).get("versions", 0))
    except Exception:
        cur = 0
    if not cur:
        return ""
    base = config.PREVIEW_BASE or f"http://127.0.0.1:{config.MAIN_PORT}"
    return (
        f"\n\n## 页面预览地址（自查用）\n"
        f"- 你**正在改**的工作目录：{base}/p/{sid}/live/index.html —— 改完刷新就是最新状态，适合边改边看\n"
        f"- 用户当前看到的上一版：{base}/p/{sid}/v{cur}/index.html\n"
        f"想确认自己改对了，就 `shot_web` 截 live 地址、再用 `view_image` 看一眼：整页只有底色说明 JS 挂了。\n"
        f"不要用 file:// 截本地文件——页面里的 `/assets/xxx.js` 是绝对路径，file:// 下必然 404，截出来只会是空白。\n"
    )


def run_turn(sid: str, n: int, prompt: str, emit, attachments: list[dict] | None = None) -> None:
    attachments = attachments or []
    t0 = time.time()
    work = store.app_dir(sid)
    has_site = (work / "index.html").exists()

    turn = store.get_turn(sid, n) or {}
    turn.update({"n": n, "prompt": prompt, "status": "running",
                 "started_at": t0, "version": 0, "stages": {}})
    if attachments:
        turn["attachments"] = attachments
    store.save_turn(sid, turn)

    # 把事件流压成「叙述 + 工具调用」的时间线，跟着 turn 一起落盘，刷新后卡片还在
    tl = Timeline()

    def emit2(evt: dict) -> None:
        try:
            tl.feed(evt)
        except Exception:
            pass
        emit(evt)

    def stage(name: str, state: str, **extra):
        if state == "start":
            hb["stage"] = name
        rec = turn.setdefault("stages", {}).setdefault(name, {})
        rec[state] = round(time.time() - t0, 2)
        if extra.get("text"):
            rec["text"] = extra["text"]
        try:
            store.save_turn(sid, turn)      # 每个阶段都落盘：刷新后阶段正文和时刻都还在
        except Exception:
            pass
        emit2({"type": "stage", "turn": n, "stage": name, "state": state,
              "elapsed": round(time.time() - t0, 2), **extra})

    emit2({"type": "turn", "turn": n, "state": "start", "prompt": prompt})

    # 全程心跳：模型一次要吐十几 KB 代码，中间几十秒一个事件都没有，前端看起来就是卡死
    hb = {"stage": "analyze"}
    stop_beat = threading.Event()

    def _beat() -> None:
        while not stop_beat.wait(1.5):
            cur = hb["stage"]
            started = (turn.get("stages", {}).get(cur) or {}).get("start") or 0
            emit2({"type": "beat", "turn": n, "stage": cur,
                   "elapsed": round(time.time() - t0, 2),
                   "stage_elapsed": round(time.time() - t0 - started, 1)})

    threading.Thread(target=_beat, daemon=True, name=f"beat-{sid}-{n}").start()

    try:
        # ---- 阶段 1：需求分析 + 方案规划（同一调用，两次事件）----
        stage("analyze", "start")
        analyze_in = prompt
        if attachments:
            names = "、".join(a.get("name", "") for a in attachments)
            analyze_in = f"{prompt}\n（用户附了 {len(attachments)} 个文件：{names}）"
        analysis, plan = pre_analyze(analyze_in, has_site)

        # 参考图先交给视觉模型读成文字，编码模型据此还原（模型会假装看过图，不能指望它自觉）
        imgs = [a["path"] for a in attachments if a.get("kind") == "image"]
        ref = analyze_image(imgs) if imgs else ""
        if ref:
            analysis = analysis + "\n\n【参考图解析】" + ref

        stage("analyze", "done", text=analysis)
        stage("plan", "done", text=plan)

        # ---- 阶段 2：代码生成 ----
        stage("code", "start")
        task = build_task_prompt(sid, n, prompt, has_site, attachments, ref)
        # 把"能用的运行时"直接写进提示词：模型不知道边界，就会偷偷换成原生实现
        task = task + runtime.prompt_block()
        # 改版轮告诉模型上一版的真实预览地址：它能截图自查，而不是靠猜
        task = task + _preview_hint(sid)
        hio = SseHumanIO(emit2, turn_no=n)
        res = engine.get().run_skill(
            engine.DEFAULT_SKILL, task,
            workdir=work, hio=hio,
            state_path=store.sdir(sid) / "state.json",
            max_iters=config.MAX_ITERS,
        )
        stopped = res.stopped_by
        output = res.output
        stage("code", "done", stopped_by=stopped)

        # ---- 阶段 3：版本落盘 ----
        v = store.snapshot_version(sid, n)
        if not v:
            raise RuntimeError("模型没有写出可用的 index.html（产物为空或过短）")

        # 落一份设计说明进版本目录：既是交付物的一部分，也让代码面板有真实目录结构
        try:
            import datetime as _dt
            stamp = _dt.datetime.now().strftime("%Y-%m-%d %H:%M")
            doc = (
                f"# 需求：{prompt.strip()[:60]}\n\n"
                f"> 版本 v{n} · {stamp} · 模型 {config.CODE_MODEL}\n\n"
                f"## 需求分析\n\n{analysis}\n\n"
                f"## 方案规划\n\n{plan}\n\n"
                f"## 产物\n\n"
                f"- `index.html` —— 结构与内容\n"
                f"- `style.css` —— 样式\n"
                f"- `app.js` —— 交互逻辑\n"
                + (
                    "\n## 参考附件\n\n"
                    + "\n".join(f"- `{a.get('name')}`（{a.get('kind')}）" for a in attachments)
                    + "\n"
                    if attachments else ""
                )
            )
            store.write_version_file(sid, v, "docs/DESIGN.md", doc)
        except Exception:
            pass

        turn.update({"status": "done", "version": v, "stopped_by": stopped,
                     "output": output[:2000], "ended_at": time.time(),
                     "timeline": tl.items[-120:]})
        store.save_turn(sid, turn)

        # ---- 阶段 3.5：静态检查 ----
        # 白屏有两类原因：模型逻辑写错，和模型引了预览环境不允许的东西。
        # 后者是确定性的，可以当场查出来，别让用户对着一片黑猜。
        try:
            issues = lint.check(store.version_dir(sid, v))
            store.save_lint(sid, v, issues)
            if issues:
                emit2({"type": "lint", "turn": n, "version": v, "items": issues,
                       "errors": len(lint.errors(issues)),
                       "headline": lint.headline(issues),
                       "prompt": lint.to_prompt(issues)})
        except Exception:
            pass

        # 首轮把会话标题改成需求摘要
        meta = store.get_meta(sid) or {}
        if n == 1 and meta.get("title") in (None, "", "新会话"):
            meta["title"] = prompt.strip().replace("\n", " ")[:18] or "新会话"
        meta["turns"] = max(int(meta.get("turns", 0)), n)
        meta["versions"] = max(int(meta.get("versions", 0)), v)
        store.save_meta(meta)

        # ---- 阶段 4：等浏览器把页面渲染出来 ----
        stage("preview", "start")
        emit2({"type": "preview", "turn": n, "version": v,
              "url": f"{config.PREVIEW_BASE}/p/{sid}/v{v}/index.html"})
        emit2({"type": "turn", "turn": n, "state": "done", "version": v,
              "elapsed": round(time.time() - t0, 2),
              "output": (output or "").strip()[:1500]})

    except Exception as e:  # noqa: BLE001
        tb = traceback.format_exc(limit=3)
        turn.update({"status": "failed", "error": f"{type(e).__name__}: {e}",
                     "ended_at": time.time(), "timeline": tl.items[-120:]})
        store.save_turn(sid, turn)
        emit2({"type": "error", "turn": n, "message": f"{type(e).__name__}: {e}", "trace": tb})
        emit2({"type": "turn", "turn": n, "state": "failed",
              "elapsed": round(time.time() - t0, 2)})

    finally:
        stop_beat.set()
