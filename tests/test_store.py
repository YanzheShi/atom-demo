"""磁盘层：会话 / 轮次 / 版本 / 托管数据 / 发布。

这一层是纯本地文件读写，最容易在没有明显报错的情况下写错，
所以断言都落在「磁盘上到底有没有这个文件」上。
"""

import json
import threading

import pytest

from app import store


# ---------------- 会话 ----------------

def test_create_session_makes_dirs_and_meta(data_dir):
    meta = store.create_session("第一个")
    assert meta["id"].startswith("s")
    assert len(meta["id"]) == 9
    for sub in ("turns", "versions", "app", "uploads"):
        assert (data_dir / "sessions" / meta["id"] / sub).is_dir()
    assert store.get_meta(meta["id"])["title"] == "第一个"


def test_get_meta_missing_returns_none(data_dir):
    assert store.get_meta("s00000000") is None


def test_list_sessions_sorted_by_updated_at(data_dir):
    a = store.create_session("A")
    b = store.create_session("B")
    ma, mb = store.get_meta(a["id"]), store.get_meta(b["id"])
    mb["updated_at"] = ma["updated_at"] + 10
    store.save_meta(mb)
    ids = [m["id"] for m in store.list_sessions()]
    assert ids[0] == b["id"]


def test_delete_session(data_dir):
    sid = store.create_session()["id"]
    assert store.delete_session(sid) is True
    assert store.get_meta(sid) is None
    assert store.delete_session(sid) is False


# ---------------- 轮次 ----------------

def test_turn_roundtrip_and_numbering(data_dir):
    sid = store.create_session()["id"]
    assert store.next_turn_no(sid) == 1
    store.save_turn(sid, {"n": 1, "prompt": "hi", "status": "done"})
    assert store.next_turn_no(sid) == 2
    store.save_turn(sid, {"n": 2, "prompt": "again", "status": "running"})
    assert [t["n"] for t in store.list_turns(sid)] == [1, 2]
    assert store.get_turn(sid, 2)["prompt"] == "again"
    assert store.get_turn(sid, 9) is None


def test_append_event_writes_jsonl(data_dir):
    sid = store.create_session()["id"]
    store.append_event(sid, 1, {"type": "turn", "state": "start"})
    store.append_event(sid, 1, {"type": "stage", "stage": "analyze"})
    p = data_dir / "sessions" / sid / "turns" / "001.events.jsonl"
    lines = [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines()]
    assert [x["type"] for x in lines] == ["turn", "stage"]


# ---------------- 版本快照 ----------------

def test_snapshot_requires_real_html(data_dir):
    """产物太短（<40 字节）视为不可用，不生成版本。"""
    sid = store.create_session()["id"]
    (store.app_dir(sid) / "index.html").write_text("<p>x", encoding="utf-8")
    assert store.snapshot_version(sid, 1) == 0
    assert store.latest_version(sid) == 0


def test_snapshot_copies_tree_and_skips_runtime_junk(data_dir):
    sid = store.create_session()["id"]
    work = store.app_dir(sid)
    (work / "index.html").write_text("<html>" + "x" * 100 + "</html>", encoding="utf-8")
    (work / "app.js").write_text("console.log(1)", encoding="utf-8")
    (work / ".skill-engine").mkdir()
    (work / ".skill-engine" / "state.json").write_text("{}", encoding="utf-8")
    (work / "index.html.bak").write_text("old", encoding="utf-8")

    v = store.snapshot_version(sid, 1)
    assert v == 1
    files = {f["name"] for f in store.list_files(sid, 1)}
    assert files == {"index.html", "app.js"}
    assert store.latest_version(sid) == 1


def test_snapshot_replaces_existing_version(data_dir):
    sid = store.create_session()["id"]
    work = store.app_dir(sid)
    (work / "index.html").write_text("<html>" + "a" * 100 + "</html>", encoding="utf-8")
    store.snapshot_version(sid, 1)
    (work / "index.html").write_text("<html>" + "b" * 100 + "</html>", encoding="utf-8")
    store.snapshot_version(sid, 1)
    assert "b" * 100 in store.read_version_file(sid, 1, "index.html")


def test_list_files_skips_hidden_entries(data_dir):
    sid = store.create_session()["id"]
    v = store.version_dir(sid, 1)
    (v / "docs").mkdir(parents=True)
    (v / "index.html").write_text("x" * 50, encoding="utf-8")
    (v / "docs" / "DESIGN.md").write_text("# d", encoding="utf-8")
    (v / ".DS_Store").write_text("junk", encoding="utf-8")
    (v / "docs" / ".hidden").write_text("junk", encoding="utf-8")

    names = {f["name"] for f in store.list_files(sid, 1)}
    assert names == {"index.html", "docs/DESIGN.md"}
    assert {f["name"]: f["lang"] for f in store.list_files(sid, 1)}["docs/DESIGN.md"] == "md"


def test_read_version_file_blocks_traversal(data_dir):
    sid = store.create_session()["id"]
    v = store.version_dir(sid, 1)
    v.mkdir(parents=True)
    (v / "index.html").write_text("safe", encoding="utf-8")
    (data_dir / "sessions" / sid / "meta.json").write_text('{"secret":1}', encoding="utf-8")

    assert store.read_version_file(sid, 1, "index.html") == "safe"
    assert store.read_version_file(sid, 1, "../meta.json") == ""
    assert store.read_version_file(sid, 1, "../../../../etc/passwd") == ""


def test_write_version_file_blocks_traversal(data_dir):
    sid = store.create_session()["id"]
    store.version_dir(sid, 1).mkdir(parents=True)
    store.write_version_file(sid, 1, "../escape.txt", "boom")
    assert not (data_dir / "sessions" / sid / "escape.txt").exists()


# ---------------- 托管数据 ----------------

def test_appdata_crud(data_dir):
    sid = store.create_session()["id"]
    assert store.data_list(sid, "todos") == []

    rec = store.data_add(sid, "todos", {"text": "写测试"})
    assert rec["id"] and rec["created_at"]
    assert [x["text"] for x in store.data_list(sid, "todos")] == ["写测试"]

    got = store.data_put(sid, "todos", rec["id"], {"done": True})
    assert got["done"] is True and got["text"] == "写测试"

    assert store.data_put(sid, "todos", "nope", {"done": True}) is None
    assert store.data_delete(sid, "todos", rec["id"]) is True
    assert store.data_delete(sid, "todos", rec["id"]) is False
    assert store.data_list(sid, "todos") == []


def test_appdata_keeps_client_id_when_given(data_dir):
    sid = store.create_session()["id"]
    rec = store.data_add(sid, "c", {"id": "mine", "v": 1})
    assert rec["id"] == "mine"


def test_appdata_concurrent_add_does_not_lose_writes(data_dir):
    """100 个并发 add 一条不能少 —— 验证 _DATA_LOCK 真的在起作用。"""
    sid = store.create_session()["id"]

    def work(i):
        store.data_add(sid, "race", {"i": i})

    threads = [threading.Thread(target=work, args=(i,)) for i in range(100)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    items = store.data_list(sid, "race")
    assert len(items) == 100
    assert len({x["id"] for x in items}) == 100


# ---------------- 发布 ----------------

def test_find_by_slug_and_latest_version(data_dir):
    sid = store.create_session()["id"]
    store.save_publish(sid, {"slug": "my-site", "status": "live", "version": 1})
    hit = store.find_by_slug("my-site")
    assert hit["sid"] == sid and hit["status"] == "live"
    assert store.find_by_slug("not-there") is None


def test_save_publish_sets_defaults(data_dir):
    sid = store.create_session()["id"]
    info = store.save_publish(sid, {"slug": "x"})
    assert info["views"] == 0
    assert "updated_at" in info
