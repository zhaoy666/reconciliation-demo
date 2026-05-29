"""
AI-Assisted Reconciliation Demo — Streamlit App

A sanitized, open-source demo of an intercompany reconciliation workflow
combining deterministic fuzzy matching with LLM-assisted judgment for
institutional finance operations.

Author: Yun Yue Zhao
"""
import io
import json
import pandas as pd
import streamlit as st
import plotly.express as px

from matcher import (
    fuzzy_match,
    llm_adjudicate,
    summarize_results,
    MatchResult,
)

st.set_page_config(
    page_title="AI Reconciliation Demo",
    page_icon="🔍",
    layout="wide",
)

# -------- Sidebar --------
with st.sidebar:
    st.title("AI Reconciliation")
    st.caption("Hybrid matching for institutional finance ops")
    st.markdown("---")
    st.markdown(
        "**Approach**\n\n"
        "1. **Deterministic fuzzy match** on description + amount + date window\n"
        "2. **LLM judge** for ambiguous cases (confidence < 90%)\n"
        "3. **Human review queue** for everything else\n"
    )
    st.markdown("---")
    st.markdown("**Config**")
    amount_tolerance = st.slider("Amount tolerance ($)", 0.0, 5.0, 0.50, 0.10)
    date_window = st.slider("Date window (days)", 0, 7, 3)
    fuzzy_threshold = st.slider("Fuzzy match threshold", 60, 100, 85)
    use_llm = st.checkbox("Enable LLM adjudication", value=True)
    st.markdown("---")
    st.caption(
        "Synthetic data only. Demo runs with sample CSVs out of the box; "
        "swap in your own to test."
    )

# -------- Header --------
st.title("🔍 AI-Assisted Reconciliation")
st.markdown(
    "Reconcile GL detail against custodian/bank transactions. "
    "Deterministic logic handles bulk volume; LLM adjudicates ambiguous matches; "
    "exceptions flow to a human review queue with full audit trail."
)

tab_upload, tab_review, tab_audit = st.tabs(
    ["1. Upload & Match", "2. Review Queue", "3. Audit Trail"]
)

# -------- TAB 1: UPLOAD & MATCH --------
with tab_upload:
    col1, col2 = st.columns(2)
    with col1:
        st.subheader("General Ledger detail")
        gl_file = st.file_uploader("Upload GL CSV", type="csv", key="gl")
        if gl_file is None:
            gl_df = pd.read_csv("data/sample_gl.csv")
            st.caption("Using sample data — `data/sample_gl.csv`")
        else:
            gl_df = pd.read_csv(gl_file)
        st.dataframe(gl_df.head(10), use_container_width=True)
        st.caption(f"{len(gl_df):,} GL transactions loaded")

    with col2:
        st.subheader("Custodian / Bank transactions")
        cust_file = st.file_uploader("Upload custodian CSV", type="csv", key="cust")
        if cust_file is None:
            cust_df = pd.read_csv("data/sample_custodian.csv")
            st.caption("Using sample data — `data/sample_custodian.csv`")
        else:
            cust_df = pd.read_csv(cust_file)
        st.dataframe(cust_df.head(10), use_container_width=True)
        st.caption(f"{len(cust_df):,} custodian transactions loaded")

    st.markdown("---")

    if st.button("▶ Run reconciliation", type="primary", use_container_width=True):
        with st.spinner("Stage 1: deterministic fuzzy matching..."):
            results = fuzzy_match(
                gl_df,
                cust_df,
                amount_tolerance=amount_tolerance,
                date_window=date_window,
                threshold=fuzzy_threshold,
            )

        if use_llm:
            ambiguous = [r for r in results if 70 <= r.confidence < 90]
            with st.spinner(
                f"Stage 2: LLM adjudication on {len(ambiguous)} ambiguous cases..."
            ):
                for r in ambiguous:
                    llm_adjudicate(r)

        st.session_state["results"] = results
        st.success(f"Reconciliation complete. {len(results)} matches processed.")

    if "results" in st.session_state:
        results = st.session_state["results"]
        summary = summarize_results(results)

        st.markdown("### Match summary")
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Auto-matched", summary["auto_matched"])
        m2.metric("LLM-adjudicated", summary["llm_matched"])
        m3.metric("Review queue", summary["needs_review"])
        m4.metric("Unmatched", summary["unmatched"])

        breakdown = pd.DataFrame(
            {
                "Status": ["Auto-matched", "LLM-adjudicated", "Review", "Unmatched"],
                "Count": [
                    summary["auto_matched"],
                    summary["llm_matched"],
                    summary["needs_review"],
                    summary["unmatched"],
                ],
            }
        )
        fig = px.bar(
            breakdown,
            x="Status",
            y="Count",
            color="Status",
            color_discrete_map={
                "Auto-matched": "#22985E",
                "LLM-adjudicated": "#1A3D7C",
                "Review": "#D4A02A",
                "Unmatched": "#C00000",
            },
        )
        fig.update_layout(showlegend=False, height=300, margin=dict(t=20, b=20))
        st.plotly_chart(fig, use_container_width=True)

# -------- TAB 2: REVIEW QUEUE --------
with tab_review:
    if "results" not in st.session_state:
        st.info("Run a reconciliation first in Tab 1.")
    else:
        review_items = [
            r for r in st.session_state["results"] if r.needs_human_review
        ]
        if not review_items:
            st.success("No items pending human review.")
        else:
            st.markdown(f"### {len(review_items)} items pending review")
            for i, item in enumerate(review_items):
                with st.expander(
                    f"#{i+1} — {item.gl_description[:60]} (conf: {item.confidence}%)"
                ):
                    c1, c2 = st.columns(2)
                    with c1:
                        st.markdown("**GL transaction**")
                        st.json(item.gl_record)
                    with c2:
                        st.markdown("**Custodian transaction**")
                        st.json(item.custodian_record or {"_": "no candidate match"})
                    if item.llm_reasoning:
                        st.markdown("**LLM reasoning**")
                        st.info(item.llm_reasoning)
                    decision = st.radio(
                        "Decision",
                        ["Pending", "Accept match", "Reject — investigate"],
                        key=f"decision_{i}",
                        horizontal=True,
                    )
                    if decision != "Pending":
                        item.human_decision = decision

# -------- TAB 3: AUDIT TRAIL --------
with tab_audit:
    if "results" not in st.session_state:
        st.info("Run a reconciliation first in Tab 1.")
    else:
        results = st.session_state["results"]
        audit_rows = []
        for r in results:
            audit_rows.append(
                {
                    "GL ID": r.gl_record.get("id"),
                    "GL Description": r.gl_description,
                    "Custodian ID": r.custodian_record.get("id") if r.custodian_record else None,
                    "Match Status": r.status,
                    "Confidence": r.confidence,
                    "Method": r.match_method,
                    "LLM Reasoning": r.llm_reasoning or "",
                    "Human Decision": r.human_decision or "",
                }
            )
        audit_df = pd.DataFrame(audit_rows)
        st.markdown("### Full audit trail")
        st.dataframe(audit_df, use_container_width=True, height=500)

        csv_buf = io.StringIO()
        audit_df.to_csv(csv_buf, index=False)
        st.download_button(
            "Download audit trail (CSV)",
            csv_buf.getvalue(),
            "reconciliation_audit.csv",
            "text/csv",
        )
