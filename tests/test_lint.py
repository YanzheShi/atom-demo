"""静态检查的测试：白屏那两类原因，必须能被确定性地抓出来。"""

from app import lint, runtime, store


def _site(root, html: str, js: str = "console.log(1)", css: str = "body{}"):
    root.mkdir(parents=True, exist_ok=True)
    (root / "index.html").write_text(html, encoding="utf-8")
    (root / "app.js").write_text(js, encoding="utf-8")
    (root / "style.css").write_text(css, encoding="utf-8")
    return root


GOOD = """<!doctype html><html><head><meta charset="utf-8">
<link rel="stylesheet" href="./style.css"></head>
<body><div id="root"></div><script src="./app.js"></script></body></html>"""


def test_clean_site_has_no_errors(tmp_path):
    d = _site(tmp_path / "v1", GOOD)
    assert lint.errors(lint.check(d)) == []


def test_external_script_is_flagged(tmp_path):
    html = GOOD.replace(
        '<script src="./app.js"></script>',
        '<script src="https://unpkg.com/react@18/umd/react.production.min.js"></script>'
        '<script src="./app.js"></script>',
    )
    d = _site(tmp_path / "v1", html)
    issues = lint.check(d)
    codes = [i["code"] for i in issues]
    assert "external-resource" in codes
    assert any("unpkg.com" in i["msg"] for i in issues)
    assert lint.errors(issues)


def test_external_image_is_flagged(tmp_path):
    html = GOOD.replace("<body>", '<body><img src="https://example.com/a.png">')
    d = _site(tmp_path / "v1", html)
    assert "external-resource" in [i["code"] for i in lint.check(d)]


def test_react_used_without_local_bundle(tmp_path):
    d = _site(tmp_path / "v1", GOOD, js="const h = React.createElement;")
    issues = lint.check(d)
    assert "react-missing" in [i["code"] for i in issues]


def test_react_used_with_local_bundle_is_fine(tmp_path):
    html = GOOD.replace(
        "<head>",
        '<head><script src="/assets/react.production.min.js"></script>'
        '<script src="/assets/react-dom.production.min.js"></script>',
    )
    d = _site(tmp_path / "v1", html,
              js="const h = React.createElement;\nReactDOM.createRoot(document.body).render(h('div'));")
    assert "react-missing" not in [i["code"] for i in lint.check(d)]


def test_missing_files_are_flagged(tmp_path):
    d = tmp_path / "v1"
    d.mkdir()
    (d / "index.html").write_text(GOOD, encoding="utf-8")
    codes = [i["code"] for i in lint.check(d)]
    assert codes.count("missing-file") == 2


def test_localstorage_only_is_warning(tmp_path):
    d = _site(tmp_path / "v1", GOOD, js="localStorage.setItem('a', 1);")
    issues = lint.check(d)
    warns = [i for i in issues if i["level"] == "warn"]
    assert warns and warns[0]["code"] == "no-host-storage"
    assert lint.errors(issues) == []      # 只是提示，不算失败


def test_headline_and_prompt_only_cover_errors(tmp_path):
    d = _site(tmp_path / "v1", GOOD, js="localStorage.setItem('a', 1);")
    issues = lint.check(d)
    assert lint.headline(issues) == ""    # 没有 error，不出红条
    assert lint.to_prompt(issues) == ""

    bad = _site(tmp_path / "v2", GOOD.replace("./app.js", "https://cdn.x/app.js"))
    issues = lint.check(bad)
    assert lint.headline(issues).startswith("静态检查未通过")
    assert "不要更换技术栈" in lint.to_prompt(issues)


def test_lint_roundtrip_in_store(made_site):
    sid, v = made_site()
    store.save_lint(sid, v, [{"level": "error", "code": "x", "msg": "m", "hint": "h"}])
    got = store.read_lint(sid, v)
    assert got and got[0]["code"] == "x"


def test_lint_api_returns_items(made_site, client):
    sid, v = made_site(
        '<!doctype html><html><head></head><body>'
        '<script src="https://unpkg.com/react@18/umd/react.production.min.js"></script>'
        '</body></html>'
    )
    r = client.get(f"/api/sessions/{sid}/versions/{v}/lint")
    assert r.status_code == 200
    body = r.json()
    assert body["errors"] >= 1
    assert "静态检查未通过" in body["headline"]
    assert body["prompt"]


def test_lint_api_404_for_missing_version(client):
    r = client.get("/api/sessions/s00000000/versions/9/lint")
    assert r.status_code == 404


def test_assets_serves_react_umd(preview_client):
    r = preview_client.get("/assets/react.production.min.js")
    assert r.status_code == 200
    assert "React" in r.text[:400]
    assert "javascript" in r.headers.get("content-type", "")
    assert "immutable" in r.headers.get("cache-control", "")


def test_assets_rejects_anything_else(preview_client):
    assert preview_client.get("/assets/evil.js").status_code == 404
    assert preview_client.get("/assets/store.py").status_code == 404


def test_assets_serves_vue_and_alpine(preview_client):
    for name in ("vue.global.prod.js", "alpine.min.js"):
        r = preview_client.get(f"/assets/{name}")
        assert r.status_code == 200, name
        assert len(r.text) > 20000, name          # 压缩后十来 KB 起，太小说明拿错了
    assert "vue" in preview_client.get("/assets/vue.global.prod.js").text[:300].lower()


def test_capabilities_lists_builtin_runtimes(client):
    body = client.get("/api/capabilities").json()
    keys = {f["key"] for f in body["frameworks"]}
    assert {"react", "vue", "alpine"} <= keys
    assert "vue.global.prod.js" in body["assets"]


def test_vue_used_without_local_bundle(tmp_path):
    d = _site(tmp_path / "v1", GOOD, js="Vue.createApp({}).mount('#app');")
    assert "vue-missing" in [i["code"] for i in lint.check(d)]


def test_vue_with_local_bundle_is_fine(tmp_path):
    html = GOOD.replace("<head>", '<head><script src="/assets/vue.global.prod.js"></script>')
    d = _site(tmp_path / "v1", html, js="Vue.createApp({}).mount('#app');")
    assert "vue-missing" not in [i["code"] for i in lint.check(d)]


def test_prompt_block_lists_runtimes_and_says_no_cdn():
    text = runtime.prompt_block()
    assert "/assets/vue.global.prod.js" in text
    assert "/assets/alpine.min.js" in text
    assert "禁止引 CDN" in text
    assert "未内置" in text

