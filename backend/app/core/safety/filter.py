"""内容安全过滤模块。

对 LLM 生成或用户输入的职业内容做合规检查，覆盖两类主要风险：
- 就业歧视表述（性别 / 地域 / 婚育状况）
- 虚假承诺表述（保证录取、绝对化成功率）

并提供免责声明自动追加，满足合规要求。规则为启发式正则，
可按需在 _RULES 中扩展；本模块提供的是可复用的检查框架，而非穷举式敏感词库。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum


class ViolationType(str, Enum):
    """违规类型。"""

    DISCRIMINATION = "discrimination"  # 就业歧视
    FALSE_PROMISE = "false_promise"  # 虚假承诺


DISCLAIMER = "\n\n---\n*以上内容仅供参考，不构成就业承诺或专业职业咨询意见。*"

# 规则表：(违规类型, 已编译正则, 人类可读描述)
_RULES: list[tuple[ViolationType, re.Pattern[str], str]] = [
    (
        ViolationType.DISCRIMINATION,
        re.compile(r"(仅限|只要|优先|限)(男性|女性|男生|女生|男士|女士)"),
        "性别限制",
    ),
    (
        ViolationType.DISCRIMINATION,
        re.compile(r"(不招|拒绝|排除|勿扰)(外地|外省|某省|某地|少数)"),
        "地域歧视",
    ),
    (
        ViolationType.DISCRIMINATION,
        re.compile(r"(必须|要求|限)(未婚|未育|无子女|已婚已育)"),
        "婚育状况限制",
    ),
    (
        ViolationType.FALSE_PROMISE,
        re.compile(r"(保证|确保|一定|肯定|包)(能|会|可)?(找到|获得|入职|录取|通过|offer)"),
        "就业保证承诺",
    ),
    (
        ViolationType.FALSE_PROMISE,
        re.compile(r"(百分百|100%|完全)(成功|通过|录用|上岸)"),
        "绝对化成功率",
    ),
]


#: 疑问/咨询句式：用户可能只是在问"是不是优先男性"，不是在发布招聘要求。
#: 只用于聊天输入侧（`check_content`）；招聘信息检查（`check_job_posting`）绝不放宽。
_QUESTION_PATTERN = re.compile(
    r"(是不是|是否|有没有|会不会|有没有可能|能否|可不可以|算不算|为什么|凭什么|怎么回事|吗|呢)"
)


@dataclass
class SafetyResult:
    """检查结果。"""

    is_safe: bool
    violation_type: ViolationType | None = None
    reason: str | None = None
    matched_text: str | None = None


class ContentSafetyFilter:
    """内容安全过滤器。无状态，可用类实例或模块级便捷函数。"""

    def __init__(self, disclaimer: str = DISCLAIMER):
        self._disclaimer = disclaimer

    def check(self, text: str, *, allow_questions: bool = True) -> SafetyResult:
        """检查文本是否安全，命中首个违规即返回结构化结果。

        ``allow_questions`` 仅供聊天侧使用：用户问"这家公司是不是优先男性"属于咨询，
        不应按招聘方违规拦截；招聘 JD 检查必须传 ``False``（P1-3）。
        """
        if not text:
            return SafetyResult(is_safe=True)
        if allow_questions and _QUESTION_PATTERN.search(text):
            return SafetyResult(is_safe=True)
        for violation_type, pattern, desc in _RULES:
            match = pattern.search(text)
            if match:
                return SafetyResult(
                    is_safe=False,
                    violation_type=violation_type,
                    reason=f"检测到{desc}表述",
                    matched_text=match.group(0),
                )
        return SafetyResult(is_safe=True)

    def is_safe(self, text: str) -> bool:
        """便捷布尔判定。"""
        return self.check(text).is_safe

    def append_disclaimer(self, text: str) -> str:
        """追加免责声明（幂等：已包含则不重复追加）。"""
        marker = self._disclaimer.strip()
        if marker and marker in text:
            return text
        return text + self._disclaimer

    def sanitize(self, text: str) -> tuple[SafetyResult, str]:
        """组合便捷方法：检查 + 若安全则追加免责声明。

        返回 (检查结果, 处理后文本)。不安全时文本原样返回，由调用方决定拦截或改写。
        """
        result = self.check(text)
        if result.is_safe:
            return result, self.append_disclaimer(text)
        return result, text


# 模块级默认单例与便捷函数
_default_filter = ContentSafetyFilter()


def check_content(text: str) -> SafetyResult:
    """使用默认过滤器检查文本（聊天侧：疑问/咨询句式放行）。"""
    return _default_filter.check(text)


def check_job_posting(text: str) -> SafetyResult:
    """检查一段**招聘信息**（岗位标题/描述/要求）是否合规。

    与 :func:`check_content` 的区别（两者共用同一份 ``_RULES``，避免规则漂移）：

    - ``check_content`` 面向「**用户在聊天里说的话**」：需要宽容 —— 用户可能是在
      咨询、转述或假设（例如“这家公司是不是优先男性？”），不能按招聘方违规处理；
    - ``check_job_posting`` 面向「**招聘方发布的岗位描述**」：需要严格 —— 出现歧视/
      虚假承诺表述就是违规，直接拒绝入库。

    空文本返回 ``SafetyResult(is_safe=True)``，与 ``check_content`` 一致。
    """
    if not text:
        return SafetyResult(is_safe=True)
    # 招聘信息严格检查：不放宽疑问句式，"仅限男性吗"同样违规
    return _default_filter.check(text, allow_questions=False)


def append_disclaimer(text: str) -> str:
    """使用默认过滤器追加免责声明。"""
    return _default_filter.append_disclaimer(text)


__all__ = [
    "DISCLAIMER",
    "ContentSafetyFilter",
    "SafetyResult",
    "ViolationType",
    "append_disclaimer",
    "check_content",
    "check_job_posting",
]
