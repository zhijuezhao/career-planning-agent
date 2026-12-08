"""`AttemptTracker` 单测（#11 重试与流式输出的边界）。

覆盖三件事：
1. 正常的多轮 ReAct（start → end → start → end）**不**触发截断；
2. 一次调用没有 end 就来了下一次 start（= 重试）→ 返回上一次的起点；
3. `pending_since` 如实反映是否有未收尾的调用。
"""

from __future__ import annotations

from app.core.chat.stream_guard import AttemptTracker


class TestAttemptTracker:
    def test_first_attempt_needs_no_truncation(self):
        tracker = AttemptTracker()
        assert tracker.begin(0) is None
        assert tracker.pending_since == 0

    def test_sequential_attempts_are_not_retries(self):
        """工具调用后的下一轮提问是正常收尾，**不能**被当成重试截掉已有内容。"""
        tracker = AttemptTracker()

        assert tracker.begin(0) is None  # 第 1 次调用
        tracker.end()  # 正常收尾
        assert tracker.begin(120) is None  # 第 2 轮：不截断
        assert tracker.pending_since == 120

    def test_relaunch_without_end_is_treated_as_retry(self):
        """第 1 次调用流了一半就断了，紧接着又开始新的调用 → 截回起点。"""
        tracker = AttemptTracker()

        assert tracker.begin(0) is None
        # 模拟流出了 40 个字符后连接中断（没有 on_chat_model_end）
        assert tracker.begin(40) == 0  # 应截断到 0
        assert tracker.pending_since == 40

    def test_retry_after_partial_earlier_turns_only_drops_current_one(self):
        """前面几轮正常问答的内容不能被误伤。"""
        tracker = AttemptTracker()

        tracker.begin(0)
        tracker.end()  # 第 1 轮正常结束，累计了 100 字
        assert tracker.begin(100) is None
        assert tracker.begin(130) == 100  # 第 2 轮重试 → 只截到 100
        tracker.end()
        assert tracker.pending_since is None
