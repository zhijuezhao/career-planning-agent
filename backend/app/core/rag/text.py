"""中文分词与检索文本构造 —— #19 混合检索的前置（2026-10-22）。

## 为什么必须有这一层

原方案是 ``to_tsvector('simple', title || ' ' || content)``。**对中文是无效的**：
PostgreSQL 的 ``simple`` 配置不做分词，一整句中文会变成**一个 lexeme**，
于是 ``plainto_tsquery('simple', '后端开发')`` 永远匹配不到任何东西 ——
关键词召回恒为 0，等于白做。

## 采用方案：应用侧分词 + PG 侧 tsvector

1. 写入时：``search_text = " ".join(jieba.cut(title + " " + content))``，
   存到 ``career_knowledge.search_text``；
2. 库里：``tsv GENERATED ALWAYS AS (to_tsvector('simple', coalesce(search_text,''))) STORED``
   + GIN 索引（生成列不会漂移，写错由数据库兜底）；
3. 查询时：同样先分词再 ``plainto_tsquery('simple', 分词结果)``。

**为什么不装 zhparser / pg_bigm**：`pgvector/pgvector:pg17` 镜像不含这些扩展，
CI 的服务容器也没有 —— 装了也会在 CI 挂掉。jieba 是纯 Python、无编译依赖，
装在应用侧即可，跨环境零风险。

## 降级策略

`jieba` 若导入失败（极端情况：依赖被裁掉），本模块返回空 token 列表而不是抛异常；
调用方（`retriever.keyword_search`）拿到空列表就返回空结果，混合检索自动退化为纯向量。
**检索精度可以降级，聊天链路不能崩。**
"""

from __future__ import annotations

import re
from typing import Iterable

from loguru import logger

try:  # pragma: no cover - 依赖是否存在由部署决定
    import jieba

    _TOKENIZER_AVAILABLE = True
except ImportError:  # pragma: no cover
    jieba = None  # type: ignore[assignment]
    _TOKENIZER_AVAILABLE = False
    logger.warning("jieba 未安装：关键词检索将退化为空结果（混合检索等价于纯向量）")

#: 只保留"有检索价值"的 token：中文、字母、数字。
#: 标点/空白做成 lexeme 只会污染 tsquery（`&`/`|`/`!` 还会被当成查询语法）。
_HAS_WORD_CHAR = re.compile(r"[0-9A-Za-z\u4e00-\u9fff]")

#: 单个 token 的长度上限（防御超长串把 tsquery 撑爆）
_MAX_TOKEN_LEN = 64


def tokenize(text: str | None) -> list[str]:
    """中文分词（去标点、去空白、去重复、保序）。

    Args:
        text: 任意文本（``None``/空串 → ``[]``）。

    Returns:
        小写化后的 token 列表；同一 token 只保留一次（``tsquery`` 里重复无意义，
        还会让 ``ts_rank`` 的语义变得难以解释）。
    """
    if not text or not text.strip() or not _TOKENIZER_AVAILABLE:
        return []

    tokens: list[str] = []
    seen: set[str] = set()
    for raw in jieba.cut(text):
        token = raw.strip().lower()
        if not token or len(token) > _MAX_TOKEN_LEN:
            continue
        if not _HAS_WORD_CHAR.search(token):
            continue
        if token in seen:
            continue
        seen.add(token)
        tokens.append(token)
    return tokens


def build_search_text(*parts: str | None) -> str:
    """把若干字段拼成"分词后用空格连接"的检索文本（写库用）。"""
    joined = " ".join(part for part in parts if part)
    return " ".join(tokenize(joined))


def to_tsquery_string(text: str | None) -> str:
    """把查询文本转成 ``plainto_tsquery`` 的输入（分词后空格分隔）。

    空文本返回空串 —— 调用方需据此**直接返回空结果**，不要把空串丢给
    ``plainto_tsquery``（它会生成一个空查询，行为随 PG 版本变化）。
    """
    return " ".join(tokenize(text))


def join_tokens(tokens: Iterable[str]) -> str:
    """token 列表 → 空格连接串（测试与脚本复用的便利函数）。"""
    return " ".join(tokens)


__all__ = [
    "build_search_text",
    "join_tokens",
    "to_tsquery_string",
    "tokenize",
]
