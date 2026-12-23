"""Safe, dependency-free tokenization helpers for SQLite FTS5."""

import re
import unicodedata


_CJK = (
    r"\u3041-\u3096\u30a1-\u30fa\u31f0-\u31ff"  # kana
    r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"  # BMP Han
    r"\U00020000-\U0002fa1f\U00030000-\U000323af"  # supplementary Han
    r"\u1100-\u11ff\u3131-\u318e\uac00-\ud7a3"  # Hangul
)
_CJK_SPLIT = re.compile(rf"([{_CJK}]+)")
_WORD_RUN = re.compile(r"[^\W_]+")
# Bound the generated disjunction even for a pasted transcript.
_MAX_MATCH_TERMS = 128


def _fold_non_cjk(segment: str) -> str:
    decomposed = unicodedata.normalize("NFKD", segment)
    stripped = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return stripped.casefold()


def build_search_tokens(text: str) -> str:
    """Return overlapping CJK bigrams and diacritic-folded word tokens."""
    tokens: list[str] = []
    for index, part in enumerate(_CJK_SPLIT.split(text)):
        if not part:
            continue
        if index % 2 == 1:
            if len(part) == 1:
                tokens.append(part)
            else:
                tokens.extend(part[pos:pos + 2] for pos in range(len(part) - 1))
        else:
            tokens.extend(_WORD_RUN.findall(_fold_non_cjk(part)))
    return " ".join(tokens)


def search_terms(text: str) -> list[str]:
    """Bound the same normalized terms for FTS and historical searches."""
    return list(dict.fromkeys(build_search_tokens(text).split()))[:_MAX_MATCH_TERMS]


def build_fts_match_query(text: str) -> str:
    """Quote every generated token so arbitrary punctuation cannot alter MATCH."""
    tokens = search_terms(text)
    # The tokenizer emits only word characters. Quoting makes even reserved
    # FTS5 words such as OR/NEAR literal; only this function inserts operators.
    return " OR ".join(f'"{token}"' for token in tokens)
