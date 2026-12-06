"""主应用 :8000 的接口契约。

只覆盖「不触发模型」的路由：会话增删查、附件上传、版本文件、发布状态、下载。
POST /turns 会起后台任务去调模型，所以这里只验它的入参校验分支。
"""

import io
import zipfile

from app import store


# ---------------- 基础 ----------------

def test_healthz_exposes_preview_base(client):
    d = client.get("/healthz").json()
    assert d["ok"] is True
    assert d["code_model"] == "secondary"
    assert "preview_base" in d and "single_port" in d


def test_index_page_served(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "你想创造什么" in r.text


# ---------------- 会话 ----------------

def test_session_crud(client):
    r = client.post("/api/sessions", json={"title": "接口测试"})
    assert r.status_code == 200
    sid = r.json()["id"]

    assert client.get(f"/api/sessions/{sid}").json()["meta"]["title"] == "接口测试"
    assert client.get("/api/sessions").json()["sessions"][0]["id"] == sid
    assert client.get("/api/sessions").json()["presets"]

    assert client.delete(f"/api/sessions/{sid}").json()["ok"] is True
    assert client.get(f"/api/sessions/{sid}").status_code == 404


def test_default_title_when_omitted(client):
    sid = client.post("/api/sessions", json={}).json()["id"]
    assert store.get_meta(sid)["title"] == "新会话"


# ---------------- 轮次（只测校验分支，不真的跑模型） ----------------

def test_turn_rejects_blank_prompt(client):
    sid = client.post("/api/sessions", json={"title": "x"}).json()["id"]
    r = client.post(f"/api/sessions/{sid}/turns", json={"prompt": "   "})
    assert r.status_code == 400


def test_turn_on_unknown_session_404(client):
    r = client.post("/api/sessions/s00000000/turns", json={"prompt": "hi"})
    assert r.status_code == 404


# ---------------- 附件 ----------------

def test_upload_text_file(client):
    sid = client.post("/api/sessions", json={"title": "x"}).json()["id"]
    r = client.post(f"/api/sessions/{sid}/uploads",
                    files=[("files", ("note.md", b"# hi", "text/markdown"))])
    assert r.status_code == 200
    up = r.json()["uploads"][0]
    assert up["name"] == "note.md"
    assert up["kind"] == "text"
    assert up["file"].startswith("01-")
    # 落盘在会话的 uploads/ 下，不在 app/ 里（否则会被快照进版本）
    assert (store.upload_dir(sid) / "01-note.md").is_file()
    assert not (store.app_dir(sid) / "note.md").exists()

    assert client.get(up["url"]).content == b"# hi"


def test_upload_sequence_increments(client):
    sid = client.post("/api/sessions", json={"title": "x"}).json()["id"]
    client.post(f"/api/sessions/{sid}/uploads",
                files=[("files", ("a.txt", b"1", "text/plain"))])
    r = client.post(f"/api/sessions/{sid}/uploads",
                    files=[("files", ("b.txt", b"2", "text/plain"))])
    assert r.json()["uploads"][0]["file"].startswith("02-")


def test_upload_rejects_pdf(client):
    sid = client.post("/api/sessions", json={"title": "x"}).json()["id"]
    r = client.post(f"/api/sessions/{sid}/uploads",
                    files=[("files", ("a.pdf", b"%PDF-1.4", "application/pdf"))])
    assert r.status_code == 415


def test_upload_rejects_oversize(client, monkeypatch):
    from app import main as main_mod

    monkeypatch.setattr(main_mod, "MAX_UPLOAD", 8)
    sid = client.post("/api/sessions", json={"title": "x"}).json()["id"]
    r = client.post(f"/api/sessions/{sid}/uploads",
                    files=[("files", ("big.txt", b"x" * 20, "text/plain"))])
    assert r.status_code == 413


def test_upload_get_blocks_traversal(client):
    sid = client.post("/api/sessions", json={"title": "x"}).json()["id"]
    r = client.get(f"/api/sessions/{sid}/uploads/%2e%2e%2fmeta.json")
    assert r.status_code == 404


def test_upload_on_unknown_session_404(client):
    r = client.post("/api/sessions/s00000000/uploads",
                    files=[("files", ("a.txt", b"1", "text/plain"))])
    assert r.status_code == 404


# ---------------- 版本文件 ----------------

def test_versions_files_and_source(client, made_site):
    sid, v = made_site()

    files = client.get(f"/api/sessions/{sid}/versions/{v}/files").json()["files"]
    assert {f["name"] for f in files} == {"index.html", "style.css"}

    src = client.get(f"/api/sessions/{sid}/versions/{v}/source",
                     params={"name": "style.css"}).json()
    assert "color:#fff" in src["text"]
    assert src["lines"] >= 1


def test_versions_missing_returns_404(client, made_site):
    sid, _ = made_site()
    assert client.get(f"/api/sessions/{sid}/versions/9/files").status_code == 404
    assert client.get(f"/api/sessions/{sid}/versions/9/source").status_code == 404


def test_source_traversal_returns_404(client, made_site):
    sid, v = made_site()
    r = client.get(f"/api/sessions/{sid}/versions/{v}/source",
                   params={"name": "../meta.json"})
    assert r.status_code == 404


# ---------------- 发布 ----------------

def test_publish_requires_a_version(client):
    sid = client.post("/api/sessions", json={"title": "x"}).json()["id"]
    assert client.post(f"/api/sessions/{sid}/publish", json={}).status_code == 400


def test_publish_flow(client, made_site):
    sid, v = made_site()

    r = client.post(f"/api/sessions/{sid}/publish", json={"slug": "todo-demo"})
    assert r.status_code == 200
    body = r.json()
    assert body["publish"]["status"] == "live"
    assert body["publish"]["version"] == v
    assert body["has_update"] is False
    assert body["latest_version"] == v
    assert "/s/todo-demo/" in body["url"]

    # 再出一版：发布态仍锁在 v1，需要手动更新
    (store.app_dir(sid) / "index.html").write_text("<html>" + "y" * 100 + "</html>",
                                                   encoding="utf-8")
    store.snapshot_version(sid, 2)
    assert client.get(f"/api/sessions/{sid}/publish").json()["has_update"] is True

    # 重新发布会把 slug 锁到最新版
    r = client.post(f"/api/sessions/{sid}/publish", json={"slug": "todo-demo"})
    assert r.json()["publish"]["version"] == 2


def test_publish_rejects_bad_slug(client, made_site):
    sid, _ = made_site()
    for bad in ("ab", "UPPER", "has space", "x" * 31):
        assert client.post(f"/api/sessions/{sid}/publish",
                           json={"slug": bad}).status_code == 400


def test_publish_slug_conflict(client, made_site):
    a, _ = made_site()
    b, _ = made_site()
    assert client.post(f"/api/sessions/{a}/publish",
                       json={"slug": "same-name"}).status_code == 200
    r = client.post(f"/api/sessions/{b}/publish", json={"slug": "same-name"})
    assert r.status_code == 409


def test_publish_status_transitions(client, made_site):
    sid, _ = made_site()
    assert client.post(f"/api/sessions/{sid}/publish/status",
                       json={"status": "live"}).status_code == 400   # 还没发布过

    client.post(f"/api/sessions/{sid}/publish", json={"slug": "state-test"})
    for st in ("paused", "unpublished", "live"):
        r = client.post(f"/api/sessions/{sid}/publish/status", json={"status": st})
        assert r.status_code == 200 and r.json()["publish"]["status"] == st

    assert client.post(f"/api/sessions/{sid}/publish/status",
                       json={"status": "whatever"}).status_code == 400


def test_publish_unknown_session_404(client):
    assert client.get("/api/sessions/s00000000/publish").status_code == 404


# ---------------- 下载 ----------------

def test_download_returns_zip(client, made_site):
    sid, v = made_site()
    r = client.get(f"/api/sessions/{sid}/download")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/zip"
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        assert "index.html" in z.namelist()


def test_download_without_version_404(client):
    sid = client.post("/api/sessions", json={"title": "x"}).json()["id"]
    assert client.get(f"/api/sessions/{sid}/download").status_code == 404
