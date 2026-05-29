"""
LLM prompts for the reconciliation demo.

Kept as a separate module so the prompt is a first-class versioned artifact —
easier to iterate, easier to audit, easier to swap in a different model
without touching the rest of the codebase.
"""

ADJUDICATION_PROMPT = """You are an institutional fund accounting analyst reviewing an ambiguous reconciliation match between a General Ledger entry and a custodian/bank transaction.

The deterministic matcher found a candidate match but couldn't reach high confidence on the description similarity. Your job is to judge whether these two records represent the same underlying economic transaction.

=== GL transaction ===
{gl_record}

=== Custodian/bank transaction ===
{custodian_record}

=== Fuzzy match score on description ===
{fuzzy_score}%

=== Judgment principles ===
- Same amount and same/adjacent date are strong evidence of a match. Trust this signal unless the description tells you otherwise.
- Description variations are normal in fund accounting: counterparty name abbreviations (e.g., "Acme Realty LLC" vs "ACME REALTY"), transaction-type variations ("Wire transfer to" vs "WIRE OUT:"), and FX vs USD descriptions are all common.
- Minor amount differences (cents) often reflect bank fees, FX rates, or rounding. Slightly larger differences ($1-50) may be wire fees on outbound transfers.
- Be suspicious of: amount differences over 1% without a clear fee explanation; descriptions that point to clearly different counterparties; descriptions that suggest different transaction types (e.g., "fee" vs "distribution").
- Trade-date vs settlement-date timing differences (T+1, T+2, T+3) are normal and expected.
- If you cannot determine with reasonable confidence, recommend human review. The cost of a false-positive match is much higher than the cost of human review.

Respond with VALID JSON ONLY in exactly this format, no other text:
{{
  "decision": "accept" or "reject" or "review",
  "confidence": <integer 0-100>,
  "reasoning": "<2-3 sentence explanation of your judgment, citing the specific signals you weighed>"
}}
"""
