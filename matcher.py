"""
Matching logic for the reconciliation demo.

Hybrid approach:
- Stage 1: deterministic fuzzy match on (amount, date, description)
- Stage 2: LLM adjudication for ambiguous cases (70-90% fuzzy confidence)
- Stage 3: flag everything else for human review

All matches preserve an audit trail (status, confidence, method, reasoning).
"""
import json
from dataclasses import dataclass
from typing import Optional

import pandas as pd
from rapidfuzz import fuzz

from prompts import ADJUDICATION_PROMPT


@dataclass
class MatchResult:
    """One reconciliation outcome with full audit trail."""

    gl_record: dict
    custodian_record: Optional[dict] = None
    gl_description: str = ""
    status: str = "unmatched"           # auto_matched | llm_matched | needs_review | unmatched
    confidence: int = 0                  # 0-100
    match_method: str = ""               # fuzzy | llm | none
    llm_reasoning: Optional[str] = None  # populated if LLM adjudicated
    human_decision: Optional[str] = None # populated in review tab
    needs_human_review: bool = False


def fuzzy_match(
    gl_df: pd.DataFrame,
    cust_df: pd.DataFrame,
    amount_tolerance: float = 0.50,
    date_window: int = 3,
    threshold: int = 85,
) -> list[MatchResult]:
    """
    For each GL transaction, find the best candidate in custodian transactions.

    Match criteria:
    - Amount within `amount_tolerance` (default $0.50)
    - Date within `date_window` days (default 3)
    - Description fuzzy match score above `threshold` (default 85)

    Returns a list of MatchResult, one per GL row.
    """
    results: list[MatchResult] = []

    # Work on a copy so we don't mutate the caller's df
    cust_df = cust_df.copy()
    cust_df["_matched"] = False

    gl_df = gl_df.copy()
    gl_df["date"] = pd.to_datetime(gl_df["date"])
    cust_df["date"] = pd.to_datetime(cust_df["date"])

    for _, gl_row in gl_df.iterrows():
        candidates = cust_df[
            (~cust_df["_matched"])
            & (abs(cust_df["amount"] - gl_row["amount"]) <= amount_tolerance)
            & (abs((cust_df["date"] - gl_row["date"]).dt.days) <= date_window)
        ]

        result = MatchResult(
            gl_record=_serializable(gl_row.to_dict()),
            gl_description=str(gl_row["description"]),
        )

        if len(candidates) == 0:
            result.status = "unmatched"
            result.match_method = "none"
            result.needs_human_review = True
            results.append(result)
            continue

        # Score every candidate by description similarity, pick the best
        best_score = 0
        best_idx = None
        for idx, cand in candidates.iterrows():
            score = fuzz.token_set_ratio(
                str(gl_row["description"]), str(cand["description"])
            )
            if score > best_score:
                best_score = score
                best_idx = idx

        result.confidence = int(best_score)
        result.custodian_record = _serializable(cust_df.loc[best_idx].to_dict())

        if best_score >= 90:
            result.status = "auto_matched"
            result.match_method = "fuzzy"
            cust_df.loc[best_idx, "_matched"] = True
        elif best_score >= threshold:
            # Ambiguous — flag for LLM (app.py calls llm_adjudicate next)
            result.status = "needs_llm"
            result.match_method = "fuzzy"
            cust_df.loc[best_idx, "_matched"] = True
        else:
            result.status = "needs_review"
            result.match_method = "fuzzy"
            result.needs_human_review = True

        results.append(result)

    return results


def llm_adjudicate(result: MatchResult) -> MatchResult:
    """
    Use Claude to judge an ambiguous candidate match.

    Mutates `result` in place: sets status, confidence, reasoning, and
    `needs_human_review`.
    """
    # Don't crash the app if no API key configured.
    # streamlit imported lazily here so the core matching logic above
    # carries no UI-framework dependency (and stays unit-testable).
    try:
        import streamlit as st
        from anthropic import Anthropic
        client = Anthropic(api_key=st.secrets["ANTHROPIC_API_KEY"])
    except Exception as exc:
        result.llm_reasoning = f"LLM unavailable ({type(exc).__name__}). Sending to human review."
        result.status = "needs_review"
        result.needs_human_review = True
        return result

    prompt = ADJUDICATION_PROMPT.format(
        gl_record=json.dumps(result.gl_record, indent=2, default=str),
        custodian_record=json.dumps(result.custodian_record, indent=2, default=str),
        fuzzy_score=result.confidence,
    )

    try:
        response = client.messages.create(
            model="claude-sonnet-4-6",
            max_tokens=500,
            messages=[{"role": "user", "content": prompt}],
        )
        text = response.content[0].text
        parsed = _extract_json(text)

        result.llm_reasoning = parsed.get("reasoning", "")
        adj_confidence = int(parsed.get("confidence", 0))
        decision = parsed.get("decision", "review").lower()

        if decision == "accept" and adj_confidence >= 80:
            result.status = "llm_matched"
            result.match_method = "llm"
            result.confidence = adj_confidence
            result.needs_human_review = False
        else:
            result.status = "needs_review"
            result.confidence = adj_confidence
            result.needs_human_review = True
    except Exception as exc:
        result.llm_reasoning = f"LLM error ({type(exc).__name__}): {exc}. Sending to human review."
        result.status = "needs_review"
        result.needs_human_review = True

    return result


def summarize_results(results: list[MatchResult]) -> dict:
    """Counts for the dashboard metrics row."""
    return {
        "auto_matched": sum(1 for r in results if r.status == "auto_matched"),
        "llm_matched": sum(1 for r in results if r.status == "llm_matched"),
        "needs_review": sum(1 for r in results if r.needs_human_review),
        "unmatched": sum(1 for r in results if r.status == "unmatched"),
    }


# -------- helpers --------
def _serializable(d: dict) -> dict:
    """Convert pandas types to JSON-serializable values."""
    out = {}
    for k, v in d.items():
        if pd.isna(v):
            out[k] = None
        elif hasattr(v, "isoformat"):
            out[k] = v.isoformat()[:10]
        elif hasattr(v, "item"):
            out[k] = v.item()
        else:
            out[k] = v
    return out


def _extract_json(text: str) -> dict:
    """Pull the first JSON object out of an LLM response."""
    start = text.find("{")
    end = text.rfind("}") + 1
    if start >= 0 and end > start:
        return json.loads(text[start:end])
    raise ValueError(f"No JSON object found in response: {text[:200]}")
