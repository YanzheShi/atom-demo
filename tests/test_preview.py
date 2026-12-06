"""产物托管 :8001 —— 预览注入、发布三态、托管数据 API。

这一层直接对外暴露生成物，路径校验和状态码错了就是安全问题，
所以每条断言都盯着 status_code 和注入内容。
"""

from app import store


# ---------------- 预览 ----------------

def test_preview_injects_probe_and_runtime(preview_client, made_site):
    sid, v = made_site()
    r = preview_client.get(f"/p/{sid}/v{v}/index.html")
    assert r.status_code == 200
    assert "__ATOMS__" in r.text
    assert f'sid: "{sid}"' in r.text
    assert "/d/" + sid in r.text
    assert "postMessage" in r.text                      # 探针
    assert "default-src 'self'" in r.headers["content-security-policy"]
    assert r.headers["cache-control"] == "no-store"


def test_preview_serves_static_asset_raw(preview_client, made_site):
    sid, v = made_site()
    r = preview_client.get(f"/p/{sid}/v{v}/style.css")
    assert r.status_code == 200
    assert r.text == "body{color:#fff}"
    assert "CSP" not in r.headers


def test_preview_missing_version_404(preview_client, made_site):
    sid, _ = made_site()
    assert preview_client.get(f"/p/{sid}/v9/index.html").status_code == 404


def test_preview_blocks_path_traversal(preview_client, made_site):
    sid, v = made_site()
    r = preview_client.get(f"/p/{sid}/v{v}/%2e%2e%2f%2e%2e%2fmeta.json")
    assert r.status_code in (403, 404)
    assert "secret" not in r.text


# ---------------- 发布 ----------------

def test_published_live_counts_views(preview_client, made_site):
    sid, v = made_site()
    store.save_publish(sid, {"slug": "site-ab", "status": "live", "version": v})

    assert preview_client.get("/s/site-ab/").status_code == 200
    assert store.get_publish(sid)["views"] == 1

    preview_client.get("/s/site-ab/style.css")
    assert store.get_publish(sid)["views"] == 1        # 只有 index 计数


def test_published_paused_returns_503(preview_client, made_site):
    sid, v = made_site()
    store.save_publish(sid, {"slug": "paused-site", "status": "paused", "version": v})
    r = preview_client.get("/s/paused-site/")
    assert r.status_code == 503
    assert "已暂停" in r.text


def test_published_unpublished_returns_404(preview_client, made_site):
    sid, v = made_site()
    store.save_publish(sid, {"slug": "gone-site", "status": "unpublished", "version": v})
    r = preview_client.get("/s/gone-site/")
    assert r.status_code == 404
    assert "页面不存在" in r.text


def test_published_unknown_slug_404(preview_client, made_site):
    r = preview_client.get("/s/never-exist/")
    assert r.status_code == 404


def test_published_rejects_malformed_slug(preview_client):
    assert preview_client.get("/s/AB/").status_code == 404
    assert preview_client.get("/s/ab/").status_code == 404


def test_published_missing_version_404(preview_client, made_site):
    sid, _ = made_site()
    store.save_publish(sid, {"slug": "stale-site", "status": "live", "version": 7})
    assert preview_client.get("/s/stale-site/").status_code == 404


# ---------------- 托管数据 API ----------------

def test_data_api_crud(preview_client, made_site):
    sid, _ = made_site()

    assert preview_client.get(f"/d/{sid}/todos").json() == {"items": []}

    r = preview_client.post(f"/d/{sid}/todos", json={"item": {"text": "买牛奶"}})
    assert r.status_code == 200
    rec = r.json()
    assert rec["text"] == "买牛奶" and rec["id"]

    assert len(preview_client.get(f"/d/{sid}/todos").json()["items"]) == 1

    r = preview_client.put(f"/d/{sid}/todos/{rec['id']}", json={"done": True})
    assert r.json()["done"] is True and r.json()["text"] == "买牛奶"

    assert preview_client.put(f"/d/{sid}/todos/nope", json={"done": True}).status_code == 404
    assert preview_client.delete(f"/d/{sid}/todos/{rec['id']}").json()["ok"] is True
    assert preview_client.delete(f"/d/{sid}/todos/{rec['id']}").json()["ok"] is False


def test_data_api_accepts_bare_object(preview_client, made_site):
    """不带 item 包装、直接发对象也要收 —— 生成物里怎么写都行。"""
    sid, _ = made_site()
    rec = preview_client.post(f"/d/{sid}/notes", json={"text": "hi"}).json()
    assert rec["text"] == "hi"


def test_data_api_rejects_non_object(preview_client, made_site):
    sid, _ = made_site()
    assert preview_client.post(f"/d/{sid}/notes", json=[1, 2, 3]).status_code == 400
    assert preview_client.post(f"/d/{sid}/notes", json="text").status_code == 400


def test_data_api_validates_sid_and_col(preview_client, made_site):
    sid, _ = made_site()
    assert preview_client.get("/d/not-a-sid/todos").status_code == 400
    assert preview_client.get(f"/d/{sid}/Bad-Name").status_code == 400     # 大写不允许
    assert preview_client.get(f"/d/{sid}/{'a' * 33}").status_code == 400   # 超长不允许


def test_data_api_isolated_per_column(preview_client, made_site):
    sid, _ = made_site()
    preview_client.post(f"/d/{sid}/a", json={"v": 1})
    preview_client.post(f"/d/{sid}/b", json={"v": 2})
    assert preview_client.get(f"/d/{sid}/a").json()["items"][0]["v"] == 1
    assert preview_client.get(f"/d/{sid}/b").json()["items"][0]["v"] == 2
