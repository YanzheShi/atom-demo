"""接缝测试：只有 engine.py（和 HIO 适配器）能碰到 skill_engine。

这条守则如果只写在注释里，三周后一定被某个"临时 import 一下"的改动破坏，
所以用 AST 把它变成一条会失败的用例。
"""

import ast
from pathlib import Path

import pytest

from app import engine
from app.engine import Engine, RunResult

APP = Path(__file__).resolve().parent.parent / "app"

# engine.py 是唯一的门面；sse_human_io.py 必须继承底座的 HumanIO 抽象基类，
# 这是引擎的扩展点本身，无法间接化（只能限制它"只 import 这一个东西"）。
ALLOWED = {"engine.py", "sse_human_io.py"}


def _module_imports(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
    return found


def _top_level_imports(path: Path) -> set[str]:
    """只看模块顶层的 import：函数体内的 import 是惰性加载，不构成启动期依赖。"""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
    return found


def _engine_imports(path: Path) -> set[str]:
    return {m for m in _module_imports(path)
            if m == "skill_engine" or m.startswith("skill_engine.")}


def test_only_engine_module_talks_to_the_harness():
    offenders = {
        p.name: sorted(_engine_imports(p))
        for p in APP.glob("*.py")
        if p.name not in ALLOWED and _engine_imports(p)
    }
    assert offenders == {}, f"这些模块绕过了 engine.py 直接依赖底座：{offenders}"


def test_human_io_adapter_only_imports_the_base_class():
    """适配器只能 import HumanIO 这一个符号，别把别的引擎能力顺进来。"""
    assert _engine_imports(APP / "sse_human_io.py") == {"skill_engine.execution.human_io"}


def test_no_module_imports_the_removed_agent_shim():
    leftovers = [p.name for p in APP.glob("*.py")
                 if "agent" in _module_imports(p) or "agent.py" == p.name]
    assert leftovers == []
    assert not (APP / "agent.py").exists()


def test_engine_module_is_lazily_loaded():
    """门面顶层不 import 底座 —— 没装 skill-engine 也能起服务、跑预览。"""
    top = {m for m in _top_level_imports(APP / "engine.py")
           if m == "skill_engine" or m.startswith("skill_engine.")}
    assert top == set()


# ---------------- 契约对象 ----------------

def test_run_result_defaults():
    res = RunResult(ok=True, output="<html>")
    assert res.stopped_by is None
    assert res.files == []


def test_run_result_is_frozen():
    res = RunResult(ok=False, output="")
    with pytest.raises(Exception):
        res.ok = True          # type: ignore[misc]


def test_describe_is_side_effect_free():
    d = Engine().describe()
    assert d["backend"] == "skill-engine"
    assert d["model"]
    assert "skill_root" in d and isinstance(d["loaded"], bool)


def test_chat_vision_without_images_short_circuits():
    """没有可用图片时不该调模型，直接返回空串。"""
    assert Engine().chat_vision("sys", "text", []) == ""


# ---------------- 业务侧对底座失联的兜底 ----------------

def test_pre_analyze_falls_back_when_engine_breaks(monkeypatch):
    from app import sessions

    def boom(*a, **kw):
        raise RuntimeError("模型挂了")

    monkeypatch.setattr(engine.get(), "chat", boom)
    analysis, plan = sessions.pre_analyze("做一个计算器", has_site=False)
    assert "做一个计算器" in analysis
    assert plan


def test_analyze_image_returns_empty_when_engine_breaks(monkeypatch, tmp_path):
    from app import sessions

    img = tmp_path / "a.png"
    img.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 64)

    def boom(*a, **kw):
        raise RuntimeError("视觉模型挂了")

    monkeypatch.setattr(engine.get(), "chat_vision", boom)
    assert sessions.analyze_image([str(img)]) == ""
