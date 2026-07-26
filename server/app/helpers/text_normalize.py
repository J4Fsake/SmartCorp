from __future__ import annotations

import unicodedata

from app.core.config import get_settings


def normalize_unicode(text: str) -> str:
    return unicodedata.normalize("NFC", text or "")


def _collapse_whitespace(text: str) -> str:
    return " ".join(text.split())


def _truncate_after_nfc(text: str, max_chars: int) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    return text[:max_chars]


def _fold_vietnamese_diacritics(text: str) -> str:
    # đ/Đ are not decomposed by NFD; fold explicitly before stripping marks.
    folded = text.replace("đ", "d").replace("Đ", "D")
    decomposed = unicodedata.normalize("NFD", folded)
    return "".join(char for char in decomposed if unicodedata.category(char) != "Mn")


def _resolve_max_chars(max_chars: int | None) -> int:
    if max_chars is not None:
        return max_chars
    return int(get_settings().EMBEDDING_MAX_CHARS or 8000)


def normalize_for_dense(text: str, *, max_chars: int | None = None) -> str:
    nfc = normalize_unicode(text)
    truncated = _truncate_after_nfc(nfc, _resolve_max_chars(max_chars))
    return _collapse_whitespace(truncated)


def normalize_for_sparse(text: str, *, max_chars: int | None = None) -> str:
    nfc = normalize_unicode(text)
    truncated = _truncate_after_nfc(nfc, _resolve_max_chars(max_chars))
    folded = _fold_vietnamese_diacritics(truncated)
    return _collapse_whitespace(folded)
