"""流式输出与「节点重试」的边界处理（#11，2026-10-22）。

## 为什么需要它

`langgraph_agent` 给 **agent 节点**加了重试（超时 / 429 / 5xx 重放一次，见
``RETRYABLE_EXCEPTIONS``）。但聊天链路是**边生成边下发**：`on_chat_model_stream`
收到一个 token，就同时做两件事 ——

1. 累加进 `assistant_content`（流结束后整段落库到 `chat_messages`）；
2. 立刻用 SSE 发给前端。

如果一次 LLM 调用**中途**失败（比如流到一半连接断了），LangGraph 会把该节点重放
一次，第二次调用的 token 会**再追加一遍** → 落库出现重复正文。

`AttemptTracker` 就是为这件事存在的：它跟踪「当前是否有一次还没收尾的 LLM 调用」。
`begin()` 时若发现上一次调用没有正常结束，说明这是一次**重试**，于是返回应该截断到
的长度，调用方据此丢弃半截输出。

## 一个必须承认的局限

**已经推给前端的 token 撤不回来。** 截断只保证**落库内容**是对的；极端情况下（流到
一半才失败）前端会短暂看到一段重复文本，而库里是干净的。这正是重试策略刻意只覆盖
「请求根本没产出 token」的失败类型（连接失败 / 429 / 5xx）的原因 —— 把这种畸形窗口
压到最小。
"""

from __future__ import annotations

__all__ = ["AttemptTracker"]


class AttemptTracker:
    """跟踪一次 SSE 流里尚未收尾的 LLM 调用起点。

    只用两个事件驱动：``on_chat_model_start`` → :meth:`begin`，
    ``on_chat_model_end`` → :meth:`end`。一次正常的 ReAct 循环里会有多次
    「start → end」（每轮工具调用后都重新问一次模型），它们都算正常收尾；
    **只有 start 之后没等到 end 就来了下一次 start**，才是重试。
    """

    __slots__ = ("_mark",)

    def __init__(self) -> None:
        self._mark: int | None = None

    def begin(self, current_length: int) -> int | None:
        """开始一次 LLM 调用。

        Args:
            current_length: 此刻已累加内容的总长度（字符数）。

        Returns:
            ``None`` —— 正常开始，无需截断；
            否则返回**应截断到的长度**（= 上一次未收尾调用的起点）。
        """
        stale = self._mark
        self._mark = current_length
        return stale

    def end(self) -> None:
        """标记当前这次 LLM 调用已正常收尾（之后的 start 不再是重试）。"""
        self._mark = None

    @property
    def pending_since(self) -> int | None:
        """当前未收尾调用的起点；``None`` 表示没有未收尾的调用。"""
        return self._mark
