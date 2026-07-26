from __future__ import annotations

import unicodedata

import pytest

from app.helpers.text_normalize import normalize_for_dense, normalize_for_sparse

from app.helpers.text_normalize import normalize_for_dense, normalize_for_sparse


def test_normalize_for_sparse_folds_vietnamese_diacritics():
    assert normalize_for_sparse("nghỉ phép") == normalize_for_sparse("nghi phep")


def test_normalize_for_dense_preserves_vietnamese_diacritics():
    assert "ỉ" in normalize_for_dense("nghỉ phép")
    assert "é" in normalize_for_dense("nghỉ phép")


def test_normalize_for_sparse_leaves_pure_english_unchanged_vs_dense():
    text = "annual leave policy"
    assert normalize_for_sparse(text) == normalize_for_dense(text)


def test_normalize_for_sparse_folds_mixed_vi_en_query():
    sparse = normalize_for_sparse("nghỉ phép HR policy")
    assert "nghi phep" in sparse
    assert "HR policy" in sparse


def test_truncation_happens_after_nfc():
    combining_sequence = "e\u0301" + ("x" * 20)
    nfc = unicodedata.normalize("NFC", combining_sequence)
    truncated = normalize_for_dense(combining_sequence, max_chars=5)
    assert len(truncated) <= 5
    assert truncated == nfc[:5]


def test_normalize_unicode_applies_nfc():
    decomposed = "e\u0301"
    assert normalize_for_dense(decomposed) == "é"
