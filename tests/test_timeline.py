"""事件流 → 时间线的归约逻辑。

`Timeline` 是从 `run_turn` 里抽出来的闭包体，抽出来就是为了能被单独测：
引擎会先连发多个 ``tool``、再连发 ``tool_result``，配对错位会让界面上的
「读取文件 12ms」显示成完全不相干的另一个文件。
"""

import json
from pathlib import Path

import pytest

from app.sessions import Timeline, _result_ok

FIXTURE = Path(__file__).parent / "fixtures" / "todo.events.jsonl"


# ---------------- 成功判定 ----------------

@pytest.mark.parametrize("text,expected", [
    ("", True),
    (None, True),
    ("ok", True),
    ("exit_code: 0", True),
    ("exit_code: 1", False),
    ("exit_code: -1", False),
    ("REJECTED by user", False),
    ("Traceback (most recent call last)", False),
    ("写入失败：错误 5", False),
])
def test_result_ok(text, expected):
    assert _result_ok(text) is expected


# ---------------- 工具调用配对 ----------------

def test_tool_label_is_split_into_name_and_args():
    tl = Timeline()
    tl.feed({"type": "tool", "name": "read_file index.html", "ts": 10.0})
    item = tl.items[0]
    assert item["k"] == "call"
    assert item["name"] == "read_file"
    assert item["args"] == "index.html"


def test_tool_args_merged_from_name_and_args_field():
    tl = Timeline()
    tl.feed({"type": "tool", "name": "write_file", "args": "{'path': 'a.js'}"})
    assert tl.items[0]["name"] == "write_file"
    assert "path" in tl.items[0]["args"]


def test_results_pair_fifo_not_lifo():
    """两个调用、两个结果：第一个结果必须配给第一个调用。"""
    tl = Timeline()
    tl.feed({"type": "tool", "name": "read_file a.html", "ts": 1.0})
    tl.feed({"type": "tool", "name": "read_file b.html", "ts": 1.5})
    tl.feed({"type": "tool_result", "text": "A 内容", "ts": 2.0})
    tl.feed({"type": "tool_result", "text": "B 内容", "ts": 3.0})

    assert tl.items[0]["args"] == "a.html" and tl.items[0]["r"] == "A 内容"
    assert tl.items[1]["args"] == "b.html" and tl.items[1]["r"] == "B 内容"
    assert tl.items[0]["ms"] == 1000
    assert tl.items[1]["ms"] == 1500


def test_result_marks_failure():
    tl = Timeline()
    tl.feed({"type": "tool", "name": "run_command rm -rf x", "ts": 1.0})
    tl.feed({"type": "tool_result", "text": "exit_code: 2", "ts": 1.1})
    assert tl.items[0]["ok"] is False


def test_unmatched_result_is_ignored():
    tl = Timeline()
    tl.feed({"type": "tool_result", "text": "孤儿结果", "ts": 1.0})
    assert tl.items == []


def test_result_text_truncated():
    tl = Timeline()
    tl.feed({"type": "tool", "name": "read_file big.html"})
    tl.feed({"type": "tool_result", "text": "x" * 1000})
    assert len(tl.items[0]["r"]) == Timeline.MAX_RESULT


# ---------------- 叙述 ----------------

def test_consecutive_say_events_are_merged():
    tl = Timeline()
    tl.feed({"type": "thinking", "text": "我想想"})
    tl.feed({"type": "text", "text": "先读文件"})
    assert len(tl.items) == 1
    assert tl.items[0]["t"] == "我想想\n先读文件"


def test_say_after_call_starts_new_item():
    tl = Timeline()
    tl.feed({"type": "thinking", "text": "第一步"})
    tl.feed({"type": "tool", "name": "read_file index.html"})
    tl.feed({"type": "thinking", "text": "第二步"})
    assert [i["k"] for i in tl.items] == ["say", "call", "say"]


def test_blank_say_is_skipped():
    tl = Timeline()
    tl.feed({"type": "thinking", "text": "   "})
    assert tl.items == []


def test_tail_limits_length():
    # 连续 say 会合并成一条，所以用交替的工具调用制造 200 个独立条目
    tl = Timeline()
    for i in range(200):
        tl.feed({"type": "tool", "name": f"read_file f{i}.html"})
    assert len(tl.items) == 200
    assert len(tl.tail()) == Timeline.MAX_ITEMS
    assert tl.tail()[-1]["args"] == "f199.html"


# ---------------- 真实事件流回放 ----------------

def _load_fixture():
    return [json.loads(line) for line in FIXTURE.read_text(encoding="utf-8").splitlines() if line.strip()]


def test_fixture_events_are_well_formed():
    events = _load_fixture()
    assert len(events) == 27
    assert all("type" in e for e in events)
    assert {e["turn"] for e in events} == {1}


def test_fixture_stage_sequence():
    events = _load_fixture()
    stages = [(e["stage"], e["state"]) for e in events if e["type"] == "stage"]
    assert stages == [("analyze", "start"), ("analyze", "done"), ("plan", "done"),
                      ("code", "start"), ("code", "done"), ("preview", "start")]


def test_fixture_replay_pairs_every_matched_call():
    """真实事件流里 tool 比 tool_result 多，配对必须既不错位也不报错。"""
    events = _load_fixture()
    tl = Timeline()
    for e in events:
        tl.feed(e)

    calls = [i for i in tl.items if i["k"] == "call"]
    n_tool = sum(1 for e in events if e["type"] == "tool")
    n_result = sum(1 for e in events if e["type"] == "tool_result")

    assert len(calls) == n_tool
    assert sum(1 for c in calls if c["r"]) == n_result
    assert all(c["name"] for c in calls)
    assert all(isinstance(c["ok"], bool) for c in calls)
    # 每个已配对调用都带耗时（结果事件和调用事件都有 ts）
    assert all(c["ms"] is not None for c in calls if c["r"])


def test_fixture_replay_keeps_preview_url():
    events = _load_fixture()
    preview = [e for e in events if e["type"] == "preview"]
    assert len(preview) == 1
    assert "/p/" in preview[0]["url"] and "/v1/" in preview[0]["url"]
