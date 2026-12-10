"""BOSS 薪资字体反混淆（S4.2）：把私有区字符（PUA）翻译回数字。

背景：
    BOSS 的列表页把薪资数字渲染成自定义字体的私用区字符（U+E000–U+F8FF）。
    Chrome 里肉眼看是"15-25K"，`textContent` 拿到的却是 `\\ue032\\ue036-\\ue033\\ue036K`。
    真机实测：**详情页的薪资是普通数字**，列表页才是字体符号——所以适配器优先用详情页，
    这里只负责"能翻就翻，翻不了就明确标记"。

字体换版怎么办：
    * `install_digit_map()` 允许用"从字体文件里算出来的对照表"覆盖默认表（动态映射）；
    * 没覆盖时用默认表 `U+E031+n → n`（真机实测有效，11 条岗位全部正确）；
    * 仍然有私有区字符 → `has_private_glyphs()` 为真，上层标记 `salary_undecoded`，
      **不当成数字参与解析**，避免把 `\\ue032` 当成 0 元。
"""

from __future__ import annotations

import re
from typing import Any, Iterable

DIGIT_BASE = 0xE031
_PRIVATE_GLYPH = re.compile(r"[\ue000-\uf8ff]")
_FONT_URL = re.compile(r"url\(\s*['\"]?([^'\")]+\.(?:woff2?|ttf|otf))", re.IGNORECASE)

#: 默认对照表：数字 0–9 依次排在 U+E031–U+E03A。
_DEFAULT_DIGITS: dict[str, str] = {chr(DIGIT_BASE + n): str(n) for n in range(10)}
#: 动态对照表（字体换版时由 `install_digit_map` 覆盖；为空则用默认表）。
_EXTRA_DIGITS: dict[str, str] = {}


def install_digit_map(mapping: dict[str, str] | None) -> None:
    """用新对照表替换默认表（键是字体里的字符，值是它代表的数字）。

    传空/None 表示退回默认表。只保留"值恰好是一个数字字符"的条目，
    避免脏数据把文字翻成奇怪的东西。
    """
    _EXTRA_DIGITS.clear()
    for char, digit in (mapping or {}).items():
        if isinstance(char, str) and len(char) == 1 and isinstance(digit, str) and digit.isdigit() and len(digit) == 1:
            _EXTRA_DIGITS[char] = digit


def digit_map() -> dict[str, str]:
    """当前生效的对照表（默认表 + 动态表，动态优先）。"""
    merged = dict(_DEFAULT_DIGITS)
    merged.update(_EXTRA_DIGITS)
    return merged


def has_private_glyphs(text: Any) -> bool:
    """文本里是否还有没翻译掉的私用区字符。"""
    return bool(_PRIVATE_GLYPH.search(str(text or "")))


def decode_text(value: Any) -> str:
    """把 PUA 数字翻回 ASCII 数字；其它字符原样保留。"""
    text = str(value or "").strip()
    if not text:
        return ""
    table = digit_map()
    return "".join(table.get(char, char) for char in text)


def collect_font_urls(css_text: str) -> list[str]:
    """从 `@font-face` 的 CSS 文本里抓字体文件地址（去重、保序）。

    只负责"找地址"，不负责下载与解析——那是 `font_refresh` 的事，
    放进这里会让纯函数模块带上网络依赖。
    """
    seen: set[str] = set()
    urls: list[str] = []
    for match in _FONT_URL.finditer(css_text or ""):
        url = match.group(1).strip()
        if url.startswith("//"):
            url = "https:" + url
        elif url.startswith("/"):
            url = "https://www.zhipin.com" + url
        if url not in seen:
            seen.add(url)
            urls.append(url)
    return urls


def glyphs_of(texts: Iterable[str]) -> set[str]:
    """收集一批文本里出现过的私用区字符（给动态建映射用）。"""
    glyphs: set[str] = set()
    for text in texts:
        glyphs.update(_PRIVATE_GLYPH.findall(str(text or "")))
    return glyphs


__all__ = [
    "DIGIT_BASE",
    "collect_font_urls",
    "decode_text",
    "digit_map",
    "glyphs_of",
    "has_private_glyphs",
    "install_digit_map",
]
