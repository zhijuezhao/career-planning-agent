"""中文分词与检索文本（`app/core/rag/text.py`）单测 —— #19。

这条链路最容易出错的地方不是"能不能分词"，而是：
* 标点/空白不能变成 token（会污染 tsquery，`&`/`|`/`!` 甚至会被当成查询语法）；
* 空输入必须安全；
* 同一个 token 不要重复（`tsquery` 里重复无意义）。
"""

from __future__ import annotations

from app.core.rag.text import build_search_text, join_tokens, to_tsquery_string, tokenize


class TestTokenize:
    def test_splits_chinese(self):
        tokens = tokenize("后端开发工程师")
        # 关键不是"分词是否合乎语言学"，而是**整句不能原样作为一个 token**
        # （那正是 `to_tsvector('simple', 中文)` 的病：一个 lexeme，永远匹配不上）
        assert len(tokens) > 1
        assert "后端开发工程师" not in tokens
        assert "开发" in tokens

    def test_query_and_document_produce_overlapping_tokens(self):
        """真正的契约：**查询与文档用同一套分词** → 交集非空才能命中。

        jieba 可能把"后端"切成「后」「端」，但只要两边一致，
        `plainto_tsquery(...) @@ tsv` 依然命中 —— 一致性比"分词是否正确"更重要。
        """
        document = tokenize("后端开发需要掌握 Python、PostgreSQL")
        query = tokenize("后端")
        assert set(query) & set(document)

    def test_keeps_ascii_terms(self):
        tokens = tokenize("需要掌握 Python 与 PostgreSQL")
        assert "python" in tokens
        assert "postgresql" in tokens

    def test_drops_punctuation_and_whitespace(self):
        tokens = tokenize("Python，Java；C++！  ")
        assert all(token.strip() for token in tokens)
        assert not any(token in {"，", "；", "！", ",", ";", "!"} for token in tokens)

    def test_deduplicates_preserving_order(self):
        tokens = tokenize("Python python PYTHON")
        assert tokens.count("python") == 1

    def test_empty_inputs(self):
        assert tokenize(None) == []
        assert tokenize("") == []
        assert tokenize("   ") == []

    def test_pure_punctuation_yields_nothing(self):
        assert tokenize("！！！？？？，。") == []

    def test_long_token_is_dropped(self):
        """防御超长串把 tsquery 撑爆（真实数据里出现过长到离谱的"词"）。"""
        assert tokenize("x" * 200) == []


class TestSearchText:
    def test_build_search_text_joins_tokens_with_space(self):
        text = build_search_text("后端开发", "需要掌握 Python")
        assert text
        assert "  " not in text
        assert "python" in text
        # 每个词之间是单个空格 → 可直接喂给 to_tsvector('simple', ...)
        assert all(part.strip() == part for part in text.split(" "))

    def test_build_search_text_skips_none_parts(self):
        assert build_search_text(None, "后端", None)

    def test_build_search_text_empty_when_no_words(self):
        assert build_search_text("！！！", None) == ""

    def test_to_tsquery_string_matches_tokenizer(self):
        assert to_tsquery_string("后端开发") == join_tokens(tokenize("后端开发"))

    def test_to_tsquery_string_empty(self):
        assert to_tsquery_string("") == ""
        assert to_tsquery_string(None) == ""
