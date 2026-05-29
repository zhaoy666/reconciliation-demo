# AI-Assisted Reconciliation — Open Demo

A sanitized open-source prototype demonstrating a hybrid AI/deterministic approach to intercompany reconciliations in institutional fund accounting workflows.

## What it demonstrates

This is a workflow-augmentation pattern, not a wholesale automation play. The institutional view of AI in finance is that LLMs are well-suited to a narrow band of judgment work — not to replacing controls and not to executing volume.

**Three-stage matching pipeline:**

1. **Deterministic fuzzy matching** handles the obvious cases (~85% of typical reconciliation volume). Matches General Ledger transactions against custodian/bank transactions on amount (within tolerance), date (within window), and description similarity (via `rapidfuzz` token-set ratio). Auto-matches at ≥90% confidence.

2. **LLM adjudication** judges ambiguous matches (typically 70-90% fuzzy confidence). The Claude Sonnet model receives the two candidate records and a structured prompt that articulates the judgment principles a fund accountant would apply: counterparty name variations, T+1/T+2 settlement timing, FX vs USD descriptions, fee adjustments. Returns `{decision, confidence, reasoning}` as JSON.

3. **Human review queue** receives everything the first two stages couldn't confidently resolve. Each item carries full audit trail: GL record, custodian candidate, fuzzy score, LLM reasoning. Reviewer accepts/rejects with a click.

Every match is logged with status, confidence, method used, and any LLM reasoning — exportable as CSV for audit documentation.

## Quickstart

```bash
git clone <this-repo>
cd reconciliation-demo
pip install -r requirements.txt
cp .streamlit/secrets.toml.example .streamlit/secrets.toml
# Edit secrets.toml and add your ANTHROPIC_API_KEY
streamlit run app.py
```

The app boots with `data/sample_gl.csv` and `data/sample_custodian.csv` loaded by default. Run a reconciliation to see the three-tier output (auto-matched / LLM-adjudicated / review queue). Upload your own CSVs to test with different data.

## Testing

The core matching logic is decoupled from the Streamlit UI (the `streamlit` import is lazy, inside the LLM adjudication function only), so the engine is unit-testable without the UI framework:

```bash
pip install -r requirements-dev.txt
pytest -v
```

14 tests cover deterministic matching (amount tolerance, date window, fuzzy thresholds, single-consumption of custodian records), result summarization, the serialization/JSON helpers, and graceful degradation of LLM adjudication when no API key is configured (it must fail safe to the human review queue). Tests run automatically on every push and pull request via GitHub Actions (`.github/workflows/tests.yml`).

## Deploy to Streamlit Community Cloud (free)

1. Push this repo to GitHub
2. Sign into [share.streamlit.io](https://share.streamlit.io)
3. Click "New app" → select the repo and `app.py`
4. In the app's Settings → Secrets, paste:
   ```
   ANTHROPIC_API_KEY = "sk-ant-..."
   ```
5. Deploy. URL is shareable immediately.

## Architecture notes

```
reconciliation-demo/
├── app.py              Streamlit UI (3 tabs)
├── matcher.py          Core matching engine + LLM adjudicator
├── prompts.py          LLM prompt (versioned separately for auditability)
├── test_matcher.py     Unit tests (14, run via pytest)
├── data/
│   ├── sample_gl.csv          Synthetic GL — 25 fund accounting entries
│   └── sample_custodian.csv   Synthetic custodian — corresponding bank records
├── requirements.txt
├── requirements-dev.txt       Test dependencies (pytest)
├── .github/workflows/
│   └── tests.yml              CI — runs pytest on push/PR
├── .streamlit/
│   └── secrets.toml.example   API key placeholder
└── README.md
```

**Why the prompts live in their own file:** institutional AI deployments treat prompts as first-class versioned artifacts. Auditors, controls reviewers, and compliance officers need to see exactly what instructions the model received, separately from the code path that called it.

**Why an LLM at all:** the test the deterministic matcher fails is the ambiguous-description case where amount and date strongly suggest a match but the description is variant enough that fuzzy scoring is below the auto-match threshold. This is exactly the type of judgment a human accountant makes in seconds; it's also exactly where LLMs deployed with proper guardrails outperform pure-rule systems.

**Why human-in-the-loop is non-negotiable:** in regulated fund accounting workflows, every booked match requires a reviewer assertion. The demo flow preserves that — LLM acceptance only reduces the human review queue, never replaces it for low-confidence cases.

## What this demo deliberately doesn't do

- Production-grade error handling, retries, observability
- Multi-currency reconciliation logic (would need FX rate lookups)
- Partial / split matches (one GL → multiple custodian lines, or vice versa)
- Time-series persistence (Postgres / S3 backing)
- User authentication / multi-tenant access controls
- Compliance reporting export (SOX, audit working papers)

Each of these is a real production requirement and a real engineering effort. The demo's scope is to show the pattern, not to ship the platform.

## Synthetic data — match difficulty profile

The included sample data exercises all three stages:

| Pattern | GL | Custodian | Expected outcome |
|---|---|---|---|
| Identical description, same date | GL-002 "Management fee" | CST-002 "MGMT FEE Q1 2026 AUTO DEBIT" | Auto-match (high fuzzy score) |
| Variant description, same amount/date | GL-006 "Brookline Holdings Due diligence" | CST-006 "BROOKLINE HOLDINGS WIRE TRANSFER" | Auto-match (token-set handles word order) |
| Small amount difference (wire fee) | GL-011 $28,750 | CST-011 $28,725 ($25 fee) | LLM judges → accept |
| Date timing T+1 | GL-001 2026-03-02 | CST-001 2026-03-03 | Within window |
| FX rounding | GL-022 $985,000 | CST-022 $984,250 | Outside tolerance → review |
| No counterparty match | (none) | CST-026 "Unexpected wire" | Unmatched |
| Bank fee no GL counterpart | (none) | CST-027 "BANK WIRE FEE $35" | Unmatched |

## Built with

- Python 3.10+
- [Streamlit](https://streamlit.io) — UI framework
- [Anthropic Python SDK](https://github.com/anthropics/anthropic-sdk-python) — Claude API
- [rapidfuzz](https://github.com/maxbachmann/RapidFuzz) — fast fuzzy string matching
- [pandas](https://pandas.pydata.org) — tabular data
- [plotly](https://plotly.com/python) — interactive charts

## License

MIT — feel free to fork, modify, and use as a starting point for your own institutional AI workflows.

---

**Author:** Yun Yue Zhao — Senior Consultant, Deloitte Finance Transformation (Real Estate)
