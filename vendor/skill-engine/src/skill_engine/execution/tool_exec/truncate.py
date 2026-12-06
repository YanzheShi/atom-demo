"""超长内容的中段折叠：保头 + 保尾 + 标注折叠量。

工业级 Agent（Claude Code 等）对超长工具输出的通行做法是两端保留、
中段折叠并明确标注折叠量——因为高价值内容经常在**尾部**：

- pytest 的 summary / 失败清单在输出最后；
- traceback 的异常行在堆栈最后；
- JSON/XML 的闭合结构在文本最后。

只保头会把最关键的尾部信息切掉；本模块提供统一实现，
供 `_truncate_msg`（工具结果总闸）与 `format_observation`
（stdout/stderr）共用。

两种调用形态：
- `truncate_middle`：回注侧总闸。max_chars 是**含标注在内的硬上限**，
  标注用英文格式（含 label / 首尾长度 / 原始长度），预留 `_MARKER_BUDGET` 字符。
- `truncate_preview`：上下文折叠侧（旧轮占位符）。preview_chars 只计**正文**，
  标注另计且极简（中文一行），因为调用方前缀已说明"已折叠"语义，
  不需要再花 160 字符重复描述。
"""

# 标注行自身也要占字符预算（含数字位数波动），预留固定余量
_MARKER_BUDGET = 160


def truncate_middle(content: str, max_chars: int, label: str = "content") -> str:
    """超限时保留头部约 70% + 尾部约 30%，中段折叠并标注。

    Args:
        content: 原始文本
        max_chars: 结果允许的最大字符数（含标注行）
        label: 标注行里的内容名（如 stdout / stderr / tool result）

    Returns:
        不超过 max_chars 的字符串；未超限时原样返回。
    """
    if not isinstance(content, str):
        content = str(content)
    if max_chars <= 0 or len(content) <= max_chars:
        return content

    keep = max_chars - _MARKER_BUDGET
    if keep <= 0:
        # 预算极小（理论边界），退化为纯头部截断并标注
        return content[:max_chars] + f"...({label} truncated)"

    head = int(keep * 0.7)
    tail = keep - head
    omitted = len(content) - head - tail
    marker = (
        f"\n...({label} truncated: omitted {omitted} chars, "
        f"showing first {head} and last {tail} of {len(content)})...\n"
    )
    return content[:head] + marker + (content[-tail:] if tail > 0 else "")


def truncate_preview(content: str, preview_chars: int, head_ratio: float = 0.7,
                     label: str = "") -> str:
    """折叠旧轮内容用的紧凑预览：保头 + 保尾 + 中文一行标注省略量。

    与 `truncate_middle` 的区别：`preview_chars` 只约束**正文**（首+尾），
    标注行另计（实测 < 40 字符）。上下文折叠的占位符前缀
    已经写了"已折叠 / 细节已省略"，标注只需交代数量，不必再吃掉 160 字符
    预算——固定 200 字符的折叠预算下，那种英文标注会把正文挤到 40 字符。

    尾部保留比例默认 30%：pytest summary、traceback 异常行、JSON 闭合结构
    都在尾部，只保头会让模型误判"输出为空 / 命令没跑"。

    Args:
        content: 原始文本
        preview_chars: 首+尾正文允许的总字符数（标注不占此预算）
        head_ratio: 头部占比（0~1，默认 0.7）
        label: 标注行前缀（如 "stdout"），空则不写

    Returns:
        原样返回（未超限）或 head + 标注 + tail；标注必含省略量。
    """
    if not isinstance(content, str):
        content = str(content)
    if preview_chars <= 0 or len(content) <= preview_chars:
        return content

    head_ratio = min(max(head_ratio, 0.0), 1.0)
    head = int(preview_chars * head_ratio)
    tail = preview_chars - head
    omitted = len(content) - head - tail
    tag = f"{label} " if label else ""
    marker = f"\n[{tag}省略 {omitted} 字符，保留首 {head} / 尾 {tail}]\n"
    return content[:head] + marker + (content[-tail:] if tail > 0 else "")
