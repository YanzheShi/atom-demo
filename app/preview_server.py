"""产物托管 :8001 —— 独立端口，天然跨源，允许产物使用 localStorage。

同时承担两件事：
1. `/p/{sid}/v{n}/...` 预览某一版产物（每次改动都换路径，天然免缓存）
2. `/s/{slug}/...` 已发布的稳定地址（发布态由 publish.json 控制）
3. `/d/{sid}/{col}` 生成应用的托管数据（同源，页面直接 fetch，不跨端口）
"""

from . import config  # noqa: F401

import re

from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse

from . import runtime, store

# 路由独立出来，供两种挂法：
#   1) 本地双端口：preview_server.app 单独跑在 :8001
#   2) 单端口部署：main.app include_router(router)，预览与发布共用 :8000
router = APIRouter()
app = FastAPI(title="Atoms Preview")

SID_RE = re.compile(r"^s[0-9a-f]{8}$")
COL_RE = re.compile(r"^[a-z0-9_-]{1,32}$")
SLUG_RE = re.compile(r"^[a-z0-9-]{6,30}$")

PAUSED_PAGE = """<!doctype html><meta charset="utf-8"><title>已暂停</title>
<body style="margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
background:#0b0f16;color:#cfd8e6;font:15px/1.6 system-ui,'PingFang SC',sans-serif">
<div style="text-align:center"><div style="font-size:34px;opacity:.35;margin-bottom:14px">◼</div>
<div style="font-size:16px;margin-bottom:6px">这个站点已暂停</div>
<div style="color:#5d6b83;font-size:13px">发布者暂时关闭了访问，稍后再来。</div></div></body>"""

GONE_PAGE = """<!doctype html><meta charset="utf-8"><title>已下线</title>
<body style="margin:0;height:100vh;display:flex;align-items:center;justify-content:center;
background:#0b0f16;color:#cfd8e6;font:15px/1.6 system-ui,'PingFang SC',sans-serif">
<div style="text-align:center"><div style="font-size:34px;opacity:.35;margin-bottom:14px">○</div>
<div style="font-size:16px;margin-bottom:6px">页面不存在</div>
<div style="color:#5d6b83;font-size:13px">这个地址还没有发布，或者已经被下线。</div></div></body>"""

PROBE = """<script>
(function(){
  var send=function(m){try{parent.postMessage(Object.assign({__atoms:1},m),'*')}catch(e){}};
  window.addEventListener('error',function(e){
    send({t:'error',msg:String(e.message||e.type),src:(e.filename||'')+':'+(e.lineno||0)});
  });
  window.addEventListener('unhandledrejection',function(e){
    send({t:'error',msg:'Unhandled promise: '+String(e.reason)});
  });
  var t0=performance.now();
  addEventListener('load',function(){
    // 不用 requestAnimationFrame 等首帧：标签页在后台时 rAF 会被挂起，
    // 量出来的耗时就成了"用户切回来的时间"（曾出现 2.3 min）。
    // 量法改成导航计时，只算真实加载。
    var nav=(performance.getEntriesByType&&performance.getEntriesByType('navigation')[0])||null;
    var ms=(nav&&nav.loadEventEnd)?(nav.loadEventEnd-nav.startTime):(performance.now()-t0);
    send({t:'ready',ms:Math.max(1,Math.round(ms))});
  });
})();
</script>
"""

# 给产物注入的运行时：让它知道自己的数据接口在哪，不用猜 sid
RUNTIME = """<script>
window.__ATOMS__ = {
  sid: "%(sid)s",
  data: "%(data)s",
  api: function (col) { return "%(data)s/" + col; }
};
</script>
"""

CSP = ("default-src 'self' 'unsafe-inline' 'unsafe-eval' data: blob:; "
       "img-src 'self' data: blob:;")

# 产物可用的本地运行时。白名单来自 web/vendor/manifest.json，加库不用改这里。
# CSP 是 'self'，所以这些文件必须同源提供，产物里写 /assets/<文件名> 即可。
@router.get("/assets/{name}")
def serve_asset(name: str):
    media = runtime.assets().get(name)
    if not media:
        raise HTTPException(404, "资源不存在")
    f = runtime.asset_path(name)
    if not f.is_file():
        raise HTTPException(404, "资源不存在")
    return FileResponse(f, media_type=media,
                        headers={"Cache-Control": "public, max-age=31536000, immutable"})


def _inject(html: str, sid: str, data_base: str) -> str:
    payload = PROBE + (RUNTIME % {"sid": sid, "data": data_base})
    low = html.lower()
    for anchor in ("<head>", "<head ", "<html>", "<!doctype html>"):
        i = low.find(anchor)
        if i != -1:
            j = html.find(">", i) + 1 if anchor != "<!doctype html>" else i + len(anchor)
            return html[:j] + payload + html[j:]
    return payload + html


def _serve_file(base, rel: str, sid: str):
    base = base.resolve()
    f = (base / (rel or "index.html")).resolve()
    if not str(f).startswith(str(base)):
        raise HTTPException(403, "越界访问")
    if not f.is_file():
        raise HTTPException(404, f"{rel} 不存在")
    if f.suffix.lower() == ".html":
        html = f.read_text(encoding="utf-8", errors="replace")
        return HTMLResponse(_inject(html, sid, f"/d/{sid}"),
                            headers={"Content-Security-Policy": CSP, "Cache-Control": "no-store"})
    return FileResponse(f)


@router.get("/p/{sid}/v{v}/{path:path}")
def serve(sid: str, v: int, path: str):
    base = store.version_dir(sid, v)
    if not base.exists():
        raise HTTPException(404, "版本不存在")
    return _serve_file(base, path, sid)


@router.get("/p/{sid}/live/{path:path}")
def serve_live(sid: str, path: str):
    """正在编辑的工作目录（不是快照）：模型改完刷新就能看到自己的改动，用于截图自查。"""
    if not store.sdir(sid).exists():
        raise HTTPException(404, "会话不存在")
    return _serve_file(store.app_dir(sid), path, sid)


@router.get("/s/{slug}/{path:path}")
def serve_published(slug: str, path: str, request: Request):
    if not SLUG_RE.match(slug):
        return HTMLResponse(GONE_PAGE, status_code=404)
    pub = store.find_by_slug(slug)
    if not pub:
        return HTMLResponse(GONE_PAGE, status_code=404)
    status = pub.get("status") or "live"
    if status == "unpublished":
        return HTMLResponse(GONE_PAGE, status_code=404)
    if status == "paused":
        return HTMLResponse(PAUSED_PAGE, status_code=503)
    base = store.version_dir(pub["sid"], int(pub.get("version") or 0))
    if not base.exists():
        return HTMLResponse(GONE_PAGE, status_code=404)
    if (path or "index.html") in ("", "index.html"):
        try:
            pub["views"] = int(pub.get("views", 0)) + 1
            store.save_publish(pub["sid"], pub)
        except Exception:
            pass
    return _serve_file(base, path, pub["sid"])


# ---------------- 生成应用的托管数据 ----------------

@router.get("/d/{sid}/{col}")
def data_list(sid: str, col: str):
    if not SID_RE.match(sid) or not COL_RE.match(col):
        raise HTTPException(400, "非法参数")
    return {"items": store.data_list(sid, col)}


@router.post("/d/{sid}/{col}")
async def data_add(sid: str, col: str, request: Request):
    if not SID_RE.match(sid) or not COL_RE.match(col):
        raise HTTPException(400, "非法参数")
    body = await request.json()
    item = body.get("item") if isinstance(body, dict) and "item" in body else body
    if not isinstance(item, dict):
        raise HTTPException(400, "body 必须是对象")
    return store.data_add(sid, col, item)


@router.put("/d/{sid}/{col}/{item_id}")
async def data_put(sid: str, col: str, item_id: str, request: Request):
    if not SID_RE.match(sid) or not COL_RE.match(col):
        raise HTTPException(400, "非法参数")
    body = await request.json()
    if not isinstance(body, dict):
        raise HTTPException(400, "body 必须是对象")
    rec = store.data_put(sid, col, item_id, body)
    if rec is None:
        raise HTTPException(404, "记录不存在")
    return rec


@router.delete("/d/{sid}/{col}/{item_id}")
def data_delete(sid: str, col: str, item_id: str):
    if not SID_RE.match(sid) or not COL_RE.match(col):
        raise HTTPException(400, "非法参数")
    return {"ok": store.data_delete(sid, col, item_id)}


@router.get("/healthz_preview")
def healthz_preview():
    return {"ok": True}


# 独立端口模式（本地调试）用这个 app；单端口部署时 main 只拿上面的 router
app.include_router(router)
app.add_api_route("/healthz", healthz_preview, methods=["GET"])
