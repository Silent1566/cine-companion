"""Safe, dependency-free tokenization helpers for SQLite FTS5."""

import re


_CJK = (
    r"\u3041-\u3096\u30a1-\u30fa\u31f0-\u31ff"  # kana
    r"\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff"  # BMP Han
    r"\U00020000-\U0002fa1f\U00030000-\U000323af"  # supplementary Han
    r"\u1100-\u11ff\u3131-\u318e\uac00-\ud7a3"  # Hangul
)
_TOKEN_RUN = re.compile(rf"(?P<cjk>[{_CJK}]+)|[A-Za-z0-9]+")
# Bound the generated disjunction even for a pasted transcript.
_MAX_MATCH_TERMS = 128


def build_search_tokens(text: str) -> str:
    """Return overlapping CJK bigrams and normalized ASCII words."""
    tokens: list[str] = []
    for match in _TOKEN_RUN.finditer(text):
        run = match.group(0)
        if match.lastgroup != "cjk":
            tokens.append(run.lower())
        elif len(run) == 1:
            tokens.append(run)
        else:
            tokens.extend(run[index:index + 2] for index in range(len(run) - 1))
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
