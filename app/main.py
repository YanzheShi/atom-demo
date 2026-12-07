"""主应用 :8000 —— 三栏 UI + API + SSE。"""

from . import config  # noqa: F401  必须最先导入

import asyncio
import io
import json
import re
import time
import zipfile

from fastapi import FastAPI, File, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from pathlib import Path

from . import engine, lint, runtime, sessions, store

app = FastAPI(title="Atoms Demo")

# 附件策略：只收图片 + 纯文本类，单文件 5MB。read_file 是 UTF-8 读取，PDF/docx 读出来是乱码。
IMAGE_EXT = {"png", "jpg", "jpeg", "gif", "webp"}
TEXT_EXT = {"md", "txt", "json", "csv", "html", "css", "js", "ts", "yml", "yaml", "log"}
MAX_UPLOAD = 5 * 1024 * 1024

# ---------------- 事件总线 ----------------

class Bus:
    def __init__(self):
        self.events: list[dict] = []
        self.subs: set[asyncio.Queue] = set()

    def publish(self, evt: dict) -> None:
        self.events.append(evt)
        if len(self.events) > 3000:
            self.events = self.events[-2000:]
        for q in list(self.subs):
            try:
                q.put_nowait(evt)
            except Exception:
                pass


BUSES: dict[str, Bus] = {}


def bus_of(sid: str) -> Bus:
    return BUSES.setdefault(sid, Bus())


# ---------------- 静态资源 ----------------

@app.get("/")
def index():
    return FileResponse(config.WEB / "index.html")


app.mount("/static", StaticFiles(directory=str(config.WEB)), name="static")

# 单端口模式：预览 / 发布 / 托管数据 三组路由直接挂到这里，公网只开一个端口
if config.SINGLE_PORT:
    from .preview_server import router as preview_router

    app.include_router(preview_router)


@app.get("/favicon.ico")
def favicon():
    # 图标是 /static/favicon.svg，这里兜一下浏览器默认的 /favicon.ico 请求，别让它变成 404 噪音
    return Response(status_code=204)


@app.get("/healthz")
def healthz():
    return {"ok": True, "ts": time.time(), "code_model": config.CODE_MODEL,
            "preview_base": config.PREVIEW_BASE, "single_port": config.SINGLE_PORT,
            "engine": engine.get().describe()}


# ---------------- 会话 ----------------

class NewSession(BaseModel):
    title: str | None = None


class TurnIn(BaseModel):
    prompt: str
    attachments: list[dict] | None = None


class PublishIn(BaseModel):
    slug: str | None = None


class PublishStatusIn(BaseModel):
    status: str


class RenderReport(BaseModel):
    turn: int
    ms: int = 0
    error: str | None = None


@app.get("/api/sessions")
def api_list():
    return {"sessions": store.list_sessions(), "presets": config.PRESET_PROMPTS}


@app.post("/api/sessions")
def api_create(body: NewSession):
    return store.create_session(body.title or "新会话")


@app.delete("/api/sessions/{sid}")
def api_delete(sid: str):
    BUSES.pop(sid, None)
    return {"ok": store.delete_session(sid)}


@app.get("/api/sessions/{sid}")
def api_session(sid: str):
    meta = store.get_meta(sid)
    if not meta:
        raise HTTPException(404, "session not found")
    return {"meta": meta, "turns": store.list_turns(sid)}


@app.post("/api/sessions/{sid}/turns")
async def api_turn(sid: str, body: TurnIn):
    if not store.get_meta(sid):
        raise HTTPException(404, "session not found")
    prompt = (body.prompt or "").strip()
    if not prompt:
        raise HTTPException(400, "prompt 不能为空")

    loop = asyncio.get_running_loop()
    b = bus_of(sid)
    n = store.next_turn_no(sid)

    def emit(evt: dict) -> None:
        try:
            store.append_event(sid, evt.get("turn") or n, evt)
        except Exception:
            pass
        loop.call_soon_threadsafe(b.publish, evt)

    asyncio.create_task(asyncio.to_thread(
        sessions.run_turn, sid, n, prompt, emit, body.attachments or []))
    return {"turn": n}


# ---------------- 附件上传 ----------------

@app.post("/api/sessions/{sid}/uploads")
async def api_upload(sid: str, files: list[UploadFile] = File(...)):
    if not store.get_meta(sid):
        raise HTTPException(404, "session not found")
    saved = []
    for f in files:
        raw_name = Path(f.filename or "file").name
        ext = raw_name.rsplit(".", 1)[-1].lower() if "." in raw_name else ""
        if ext not in IMAGE_EXT and ext not in TEXT_EXT:
            raise HTTPException(415, f"不支持的文件类型：.{ext}（只收图片和纯文本类）")
        data = await f.read()
        if not data:
            continue
        if len(data) > MAX_UPLOAD:
            raise HTTPException(413, f"{raw_name} 超过 5MB")
        seq = store.next_upload_seq(sid)
        disk_name = f"{seq:02d}-{raw_name}"
        p = store.upload_dir(sid) / disk_name
        p.write_bytes(data)
        saved.append({
            "name": raw_name,
            "file": disk_name,
            "path": str(p.resolve()),
            "size": len(data),
            "kind": "image" if ext in IMAGE_EXT else "text",
            "url": f"/api/sessions/{sid}/uploads/{disk_name}",
        })
    return {"uploads": saved}


@app.get("/api/sessions/{sid}/uploads/{name}")
def api_upload_get(sid: str, name: str):
    base = store.upload_dir(sid).resolve()
    target = (base / name).resolve()
    if not str(target).startswith(str(base)) or not target.is_file():
        raise HTTPException(404, "not found")
    return FileResponse(target)


@app.post("/api/sessions/{sid}/render-report")
def api_render_report(sid: str, body: RenderReport):
    turn = store.get_turn(sid, body.turn)
    elapsed = body.ms / 1000.0
    if turn:
        st = turn.setdefault("stages", {}).setdefault("preview", {})
        # 有些路径下 preview 的 start 只在 SSE 里出现过、没落盘，这里补一个，
        # 否则下面 done 会以 0 为基准，前端算出来的耗时会变成负数
        if st.get("start") is None:
            st["start"] = round(max(0.0, time.time() - turn.get("started_at", time.time())), 2)
        # done 以「开始渲染的时刻 + 真实渲染耗时」为准，避免刷新页面时把等待时间算进去
        st["done"] = round((st.get("start") or 0) + elapsed, 2)
        st["render_ms"] = body.ms
        elapsed = st["done"]
        if body.error:
            turn["render_error"] = body.error
        store.save_turn(sid, turn)
    bus_of(sid).publish({"type": "stage", "turn": body.turn, "stage": "preview",
                         "state": "done", "elapsed": elapsed,
                         "render_ms": body.ms, "error": body.error})
    return {"ok": True, "elapsed": elapsed}


@app.get("/api/sessions/{sid}/versions/{v}/files")
def api_files(sid: str, v: int):
    files = store.list_files(sid, v)
    if not files:
        raise HTTPException(404, "版本不存在")
    return {"files": files}


@app.get("/api/sessions/{sid}/versions/{v}/source")
def api_source(sid: str, v: int, name: str = "index.html"):
    text = store.read_version_file(sid, v, name)
    if not text:
        raise HTTPException(404, "source not found")
    return {"name": name, "text": text, "lines": text.count("\n") + 1}


@app.get("/api/capabilities")
def api_capabilities():
    """当前内置的前端运行时清单（来自 web/vendor/manifest.json）。"""
    return runtime.capabilities()


@app.get("/api/sessions/{sid}/versions/{v}/lint")
def api_lint(sid: str, v: int):
    """某一版的静态检查结果。

    每次现算：版本目录虽然落盘后就不该再变，但缓存一旦陈旧比不缓存更误导人
    （检查本身是几毫秒级的字符串扫描，不值得为它冒这个险）。
    """
    if not store.version_dir(sid, v).exists():
        raise HTTPException(404, "版本不存在")
    items = lint.check(store.version_dir(sid, v))
    store.save_lint(sid, v, items)
    return {"version": v, "items": items,
            "errors": len(lint.errors(items)),
            "headline": lint.headline(items),
            "prompt": lint.to_prompt(items)}


# ---------------- 发布（publish） ----------------

SLUG_RE = re.compile(r"^[a-z0-9-]{6,30}$")


def _pub_payload(sid: str, pub: dict | None) -> dict:
    latest = store.latest_version(sid)
    out = {"publish": pub, "latest_version": latest,
           "has_update": bool(pub and latest and int(pub.get("version") or 0) < latest)}
    if pub and pub.get("slug"):
        out["url"] = f"{config.PREVIEW_BASE}/s/{pub['slug']}/"
    return out


@app.get("/api/sessions/{sid}/publish")
def api_publish_get(sid: str):
    if not store.get_meta(sid):
        raise HTTPException(404, "session not found")
    return _pub_payload(sid, store.get_publish(sid))


@app.post("/api/sessions/{sid}/publish")
def api_publish(sid: str, body: PublishIn):
    if not store.get_meta(sid):
        raise HTTPException(404, "session not found")
    latest = store.latest_version(sid)
    if not latest:
        raise HTTPException(400, "还没有可发布的版本")
    pub = store.get_publish(sid) or {}
    slug = (body.slug or pub.get("slug") or sid).strip().lower()
    if not SLUG_RE.match(slug):
        raise HTTPException(400, "站点名要 6–30 位，只能小写字母、数字、连字符")
    other = store.find_by_slug(slug)
    if other and other.get("sid") != sid:
        raise HTTPException(409, "这个站点名已经被占用")
    pub.update({"slug": slug, "status": "live", "version": latest,
                "published_at": pub.get("published_at") or time.time()})
    store.save_publish(sid, pub)
    return _pub_payload(sid, pub)


@app.post("/api/sessions/{sid}/publish/status")
def api_publish_status(sid: str, body: PublishStatusIn):
    pub = store.get_publish(sid)
    if not pub:
        raise HTTPException(400, "还没发布过")
    if body.status not in ("live", "paused", "unpublished"):
        raise HTTPException(400, "status 只能是 live / paused / unpublished")
    pub["status"] = body.status
    store.save_publish(sid, pub)
    return _pub_payload(sid, pub)


@app.get("/api/sessions/{sid}/download")
def api_download(sid: str):
    meta = store.get_meta(sid)
    if not meta:
        raise HTTPException(404, "session not found")
    v = store.latest_version(sid)
    d = store.version_dir(sid, v)
    if not d.exists():
        raise HTTPException(404, "还没有产物")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in d.rglob("*"):
            if p.is_file():
                z.write(p, p.relative_to(d))
    buf.seek(0)
    return StreamingResponse(
        buf, media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{sid}-v{v}.zip"'},
    )


# ---------------- SSE ----------------

def _sse(evt: dict) -> str:
    return f"data: {json.dumps(evt, ensure_ascii=False)}\n\n"


@app.get("/api/sessions/{sid}/stream")
async def api_stream(sid: str):
    b = bus_of(sid)
    q: asyncio.Queue = asyncio.Queue()
    b.subs.add(q)

    async def gen():
        try:
            for evt in list(b.events):
                yield _sse(evt)
            yield ": connected\n\n"
            while True:
                try:
                    evt = await asyncio.wait_for(q.get(), timeout=15)
                    yield _sse(evt)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
        finally:
            b.subs.discard(q)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={
        "Cache-Control": "no-cache",
        "Connection": "keep-alive",
        "X-Accel-Buffering": "no",
    })
