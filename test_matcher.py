"""
Unit tests for the reconciliation matcher.

Covers the deterministic matching logic and helpers. The LLM adjudication
path is tested for graceful degradation (no API key -> human review); the
happy path is integration-tested manually since it requires a live API call.

Run: pytest -v
"""
import json

import pandas as pd
import pytest

from matcher import (
    MatchResult,
    fuzzy_match,
    llm_adjudicate,
    summarize_results,
    _serializable,
    _extract_json,
)


# ----------------------------------------------------------------------
# Fixtures
# ----------------------------------------------------------------------
@pytest.fixture
def gl():
    """Three GL rows: a clean match, an amount/date match with a bad description, an orphan."""
    return pd.DataFrame(
        [
            {"id": "GL-1", "date": "2026-03-05", "description": "Management fee Q1 2026", "amount": 500.00},
            {"id": "GL-2", "date": "2026-03-02", "description": "Wire transfer to Acme Realty", "amount": 1000.00},
            {"id": "GL-3", "date": "2026-03-10", "description": "Orphan transaction", "amount": 9999.00},
        ]
    )


@pytest.fixture
def custodian():
    return pd.DataFrame(
        [
            # Identical description -> token_set_ratio == 100 -> auto_match
            {"id": "CST-1", "date": "2026-03-05", "description": "Management fee Q1 2026", "amount": 500.00},
            # Amount + date match GL-2, but description is unrelated -> low score -> review
            {"id": "CST-2", "date": "2026-03-02", "description": "zzz unrelated payment qqq", "amount": 1000.00},
            # Matches nothing in GL
            {"id": "CST-3", "date": "2026-03-20", "description": "Random", "amount": 5555.00},
        ]
    )


# ----------------------------------------------------------------------
# fuzzy_match — core behavior
# ----------------------------------------------------------------------
def test_returns_one_result_per_gl_row(gl, custodian):
    results = fuzzy_match(gl, custodian)
    assert len(results) == len(gl)
    assert all(isinstance(r, MatchResult) for r in results)


def test_identical_description_auto_matches(gl, custodian):
    results = fuzzy_match(gl, custodian)
    r1 = next(r for r in results if r.gl_record["id"] == "GL-1")
    assert r1.status == "auto_matched"
    assert r1.confidence == 100
    assert r1.match_method == "fuzzy"
    assert r1.custodian_record["id"] == "CST-1"
    assert r1.needs_human_review is False


def test_amount_date_match_but_bad_description_needs_review(gl, custodian):
    results = fuzzy_match(gl, custodian)
    r2 = next(r for r in results if r.gl_record["id"] == "GL-2")
    # A candidate exists (amount + date align) but description score is below threshold
    assert r2.custodian_record is not None
    assert r2.custodian_record["id"] == "CST-2"
    assert r2.status == "needs_review"
    assert r2.needs_human_review is True


def test_no_candidate_is_unmatched(gl, custodian):
    results = fuzzy_match(gl, custodian)
    r3 = next(r for r in results if r.gl_record["id"] == "GL-3")
    assert r3.status == "unmatched"
    assert r3.custodian_record is None
    assert r3.match_method == "none"
    assert r3.needs_human_review is True


# ----------------------------------------------------------------------
# fuzzy_match — amount tolerance
# ----------------------------------------------------------------------
def test_amount_within_tolerance_matches():
    gl = pd.DataFrame([{"id": "G", "date": "2026-01-01", "description": "fee", "amount": 100.00}])
    cust = pd.DataFrame([{"id": "C", "date": "2026-01-01", "description": "fee", "amount": 100.40}])
    results = fuzzy_match(gl, cust, amount_tolerance=0.50)
    assert results[0].custodian_record is not None
    assert results[0].status == "auto_matched"


def test_amount_outside_tolerance_no_match():
    gl = pd.DataFrame([{"id": "G", "date": "2026-01-01", "description": "fee", "amount": 100.00}])
    cust = pd.DataFrame([{"id": "C", "date": "2026-01-01", "description": "fee", "amount": 100.40}])
    results = fuzzy_match(gl, cust, amount_tolerance=0.30)
    assert results[0].status == "unmatched"
    assert results[0].custodian_record is None


# ----------------------------------------------------------------------
# fuzzy_match — date window
# ----------------------------------------------------------------------
def test_date_within_window_matches():
    gl = pd.DataFrame([{"id": "G", "date": "2026-01-01", "description": "fee", "amount": 100.00}])
    cust = pd.DataFrame([{"id": "C", "date": "2026-01-04", "description": "fee", "amount": 100.00}])
    results = fuzzy_match(gl, cust, date_window=3)
    assert results[0].status == "auto_matched"


def test_date_outside_window_no_match():
    gl = pd.DataFrame([{"id": "G", "date": "2026-01-01", "description": "fee", "amount": 100.00}])
    cust = pd.DataFrame([{"id": "C", "date": "2026-01-10", "description": "fee", "amount": 100.00}])
    results = fuzzy_match(gl, cust, date_window=3)
    assert results[0].status == "unmatched"


# ----------------------------------------------------------------------
# fuzzy_match — a custodian record is consumed only once
# ----------------------------------------------------------------------
def test_custodian_record_not_double_matched():
    gl = pd.DataFrame(
        [
            {"id": "G1", "date": "2026-01-01", "description": "identical desc", "amount": 100.00},
            {"id": "G2", "date": "2026-01-01", "description": "identical desc", "amount": 100.00},
        ]
    )
    cust = pd.DataFrame(
        [{"id": "C1", "date": "2026-01-01", "description": "identical desc", "amount": 100.00}]
    )
    results = fuzzy_match(gl, cust)
    matched = [r for r in results if r.custodian_record is not None and r.status == "auto_matched"]
    # Only one GL row can claim the single custodian record
    assert len(matched) == 1
    unmatched = [r for r in results if r.status == "unmatched"]
    assert len(unmatched) == 1


# ----------------------------------------------------------------------
# summarize_results
# ----------------------------------------------------------------------
def test_summarize_counts(gl, custodian):
    results = fuzzy_match(gl, custodian)
    summary = summarize_results(results)
    assert summary["auto_matched"] == 1            # GL-1
    assert summary["unmatched"] == 1               # GL-3
    # GL-2 (needs_review) and GL-3 (unmatched) both flag for human review
    assert summary["needs_review"] == 2
    assert summary["llm_matched"] == 0


# ----------------------------------------------------------------------
# llm_adjudicate — graceful degradation
# ----------------------------------------------------------------------
def test_llm_adjudicate_routes_to_review_without_api_key():
    """With no API key configured, adjudication must fail safe to human review."""
    result = MatchResult(
        gl_record={"id": "G", "description": "x", "amount": 1.0},
        custodian_record={"id": "C", "description": "y", "amount": 1.0},
        gl_description="x",
        status="needs_llm",
        confidence=82,
    )
    llm_adjudicate(result)
    assert result.needs_human_review is True
    assert result.status == "needs_review"
    assert result.llm_reasoning is not None


# ----------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------
def test_serializable_handles_nan_and_timestamps():
    row = {"a": 1, "b": pd.NaT, "c": pd.Timestamp("2026-03-05"), "d": "text"}
    out = _serializable(row)
    assert out["a"] == 1
    assert out["b"] is None
    assert out["c"] == "2026-03-05"
    assert out["d"] == "text"


def test_extract_json_parses_embedded_object():
    text = 'Sure, here is the result:\n{"decision": "accept", "confidence": 88}\nDone.'
    parsed = _extract_json(text)
    assert parsed["decision"] == "accept"
    assert parsed["confidence"] == 88


def test_extract_json_raises_when_absent():
    with pytest.raises(ValueError):
        _extract_json("there is no json object here")
