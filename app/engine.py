"""与底层 agent harness 的唯一接缝。

业务层（sessions / main / store）不认识 skill-engine，只认识这里的四个入口：

    engine.get()                                        -> Engine
    engine.chat(messages, max_tokens)                   -> str
    engine.chat_vision(system, text, image_urls, ...)   -> str
    engine.run_skill(name, task, workdir=..., hio=...)  -> RunResult

换底座（换别的 harness、或者自己写一个 loop）时只改这个文件，
其他模块一行不用动 —— tests/test_engine_adapter.py 会用 AST 盯着这条线。

底座只在真正要跑活的时候才 import（惰性加载）：
只开预览、跑单测、看静态页，都不需要装 skill-engine。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace

from . import config

# 默认技能：项目自己写的生成契约（skills/webgen/SKILL.md）
DEFAULT_SKILL = "webgen"


@dataclass(frozen=True)
class RunResult:
    """一次技能执行的结果。业务只依赖这三个字段，别把底座的 dict 漏出去。"""

    ok: bool
    output: str
    stopped_by: str | None = None
    files: list[str] = field(default_factory=list)


_impl: SimpleNamespace | None = None


def _load() -> SimpleNamespace:
    """惰性 import 底座。所有对 skill_engine 的符号依赖都收敛在这里。"""
    global _impl
    if _impl is not None:
        return _impl

    # 必须在 import skill_engine 之前设置：决定引擎读哪份 config.yml。
    # config.py 也设了一次（它保证自己最先被导入），这里重设一次防止导入顺序被改动。
    os.environ.setdefault("SKILL_ENGINE_CONFIG_YAML", str(config.ROOT / "config.yml"))

    from skill_engine.config import get_llm_by_profile
    from skill_engine.execution.assembler import Assembler
    from skill_engine.execution.executor import Executor
    from skill_engine.execution.tool_dispatch import ToolDispatchRunner
    from skill_engine.models import MatchResult
    from skill_engine.routing.discovery import discover
    from skill_engine.routing.registry import Registry

    _impl = SimpleNamespace(
        get_llm_by_profile=get_llm_by_profile,
        Assembler=Assembler,
        Executor=Executor,
        ToolDispatchRunner=ToolDispatchRunner,
        MatchResult=MatchResult,
        discover=discover,
        Registry=Registry,
    )
    return _impl


def _to_text(resp) -> str:
    """把底座返回的响应对象压成纯文本（不同 provider 的形状不一样）。"""
    content = getattr(resp, "content", resp)
    if isinstance(content, list):
        content = "".join(
            str(item.get("text", "")) if isinstance(item, dict) else str(item)
            for item in content
        )
    return str(content).strip()


class Engine:
    """门面。一个实例对应一套 skill 根目录 + 一个模型 profile。"""

    def __init__(self, skill_roots: Path | str | None = None):
        self.skill_root = Path(skill_roots or config.SKILLS)
        self._registry = None

    # ---------------- 对话 ----------------

    def chat(self, messages, max_tokens: int | None = None) -> str:
        """一问一答，返回纯文本。messages 用 (role, content) 元组列表。"""
        llm = _load().get_llm_by_profile(config.FAST_MODEL)
        if max_tokens:
            try:
                llm = llm.bind(max_tokens=max_tokens)
            except Exception:
                pass
        return _to_text(llm.invoke(messages))

    def chat_vision(self, system: str, text: str, image_urls: list[str],
                    max_tokens: int | None = None) -> str:
        """带图的一问一答。调用方只给图片 URL，多模态消息结构留在这里。"""
        if not image_urls:
            return ""
        blocks = [{"type": "image_url", "image_url": {"url": u}} for u in image_urls]
        content = [{"type": "text", "text": text}, *blocks]
        return self.chat([("system", system), ("human", content)], max_tokens)

    # ---------------- 技能 ----------------

    @property
    def registry(self):
        if self._registry is None:
            impl = _load()
            self._registry = impl.Registry(impl.discover(roots=[self.skill_root]))
        return self._registry

    def has_skill(self, name: str) -> bool:
        try:
            return self.registry.load_skill(name) is not None
        except Exception:
            return False

    def run_skill(self, skill_name: str, task: str, *, workdir: Path | str,
                  hio, state_path: Path | str | None = None,
                  max_iters: int = 30) -> RunResult:
        """在 workdir 里跑一个技能，工具调用过程经 hio 回调出去。"""
        impl = _load()
        skill = self.registry.load_skill(skill_name)
        if skill is None:
            raise RuntimeError(f"技能 {skill_name} 未找到，检查目录 {self.skill_root}")

        root = str(workdir)
        executor = impl.Executor(timeout=config.CMD_TIMEOUT, allow_all=True, sandbox=False)
        runner = impl.ToolDispatchRunner(
            executor,
            impl.Assembler(executor=executor),
            human_io=hio,
            working_root=root,
            trusted_root=root,
            plain_text=False,
            verbose=False,
        )
        # 技能参数占位符是底座的约定（$ARGUMENTS / $0），别外泄到业务层
        match = impl.MatchResult(skill=skill, score=1.0, method="name",
                                 arguments={"$ARGUMENTS": task, "$0": task})
        raw = runner.run(match, impl.get_llm_by_profile(config.CODE_MODEL),
                         max_iterations=max_iters,
                         state_path=str(state_path) if state_path else None,
                         session_mode=True) or {}

        output = raw.get("output") or ""
        ctx = raw.get("ctx") or {}
        return RunResult(
            ok=bool(output),
            output=output,
            stopped_by=raw.get("stopped_by"),
            files=list(ctx.get("files_created") or []),
        )

    # ---------------- 自述 ----------------

    def describe(self) -> dict:
        """给 /healthz 和排障用：现在挂的是哪个后端、跑哪个模型。"""
        return {
            "backend": "skill-engine",
            "model": config.CODE_MODEL,
            "skill_root": str(self.skill_root),
            "loaded": _impl is not None,
        }


_default: Engine | None = None


def get() -> Engine:
    """进程内单例。"""
    global _default
    if _default is None:
        _default = Engine()
    return _default
