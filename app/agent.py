"""引擎装配：把 vendor/skill-engine 当库用（不 shell out CLI）。"""

from . import config  # noqa: F401  必须最先导入：决定 config.yml 指向

from skill_engine.config import get_llm_by_profile
from skill_engine.execution.assembler import Assembler
from skill_engine.execution.executor import Executor
from skill_engine.execution.tool_dispatch import ToolDispatchRunner
from skill_engine.routing.discovery import discover
from skill_engine.routing.registry import Registry

SKILL_NAME = "webgen"

_registry = None


def registry() -> Registry:
    global _registry
    if _registry is None:
        index = discover(roots=[config.SKILLS])
        _registry = Registry(index)
    return _registry


def load_skill():
    skill = registry().load_skill(SKILL_NAME)
    if skill is None:
        raise RuntimeError(f"技能 {SKILL_NAME} 未找到，检查目录 {config.SKILLS}")
    return skill


def code_llm():
    return get_llm_by_profile(config.CODE_MODEL)


def fast_llm():
    return get_llm_by_profile(config.FAST_MODEL)


def build_runner(working_root, human_io) -> ToolDispatchRunner:
    executor = Executor(timeout=config.CMD_TIMEOUT, allow_all=True, sandbox=False)
    assembler = Assembler(executor=executor)
    return ToolDispatchRunner(
        executor,
        assembler,
        human_io=human_io,
        working_root=str(working_root),
        trusted_root=str(working_root),
        plain_text=False,
        verbose=False,
    )
