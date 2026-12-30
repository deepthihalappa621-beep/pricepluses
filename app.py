"""PricePulse Streamlit Dashboard Application Entrypoint."""

from __future__ import annotations

import streamlit as st
from sqlalchemy import select

from dashboard import (
    competitors,
    flash_sales,
    forecasting,
    inventory,
    overview,
    pricing,
    products,
    reports,
    settings as settings_page,
)
from database.db import init_db, session_scope
from database.models import User
from database.seed_data import verify_password
from ml.model_loader import load_model_bundle

st.set_page_config(
    page_title="PricePulse | Adaptive Dynamic Pricing Engine",
    page_icon="💎",
    layout="wide",
    initial_sidebar_state="expanded",
)

# Executive SaaS dark glassmorphic CSS styling
st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@500;600&display=swap');

    html, body, [class*="css"] {
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
    }

    /* App canvas subtle ambient radial glow */
    .stApp {
        background:
            radial-gradient(circle at 12% 8%, rgba(56, 189, 248, 0.10), transparent 32%),
            radial-gradient(circle at 88% 12%, rgba(16, 185, 129, 0.09), transparent 34%),
            linear-gradient(180deg, #090E1A 0%, #0B1120 100%);
    }

    .block-container {
        padding-top: 1.25rem;
        padding-bottom: 2.5rem;
        max-width: 1440px;
    }

    /* Sidebar glass surface & pill navigation */
    [data-testid="stSidebar"] {
        background: linear-gradient(180deg, #0F172A 0%, #0B1120 100%);
        border-right: 1px solid rgba(148, 163, 184, 0.14);
    }

    [data-testid="stSidebar"] [role="radiogroup"] {
        gap: 0.35rem;
    }

    [data-testid="stSidebar"] [role="radiogroup"] label {
        padding: 0.48rem 0.75rem;
        border-radius: 10px;
        border: 1px solid transparent;
        transition: all 0.18s ease;
        margin-bottom: 2px;
    }

    [data-testid="stSidebar"] [role="radiogroup"] label:hover {
        background: rgba(56, 189, 248, 0.10);
        border-color: rgba(56, 189, 248, 0.25);
    }

    [data-testid="stSidebar"] [role="radiogroup"] label:has(input:checked) {
        background: linear-gradient(90deg, rgba(56, 189, 248, 0.20), rgba(16, 185, 129, 0.14));
        border: 1px solid rgba(56, 189, 248, 0.45);
        box-shadow: 0 4px 14px rgba(14, 165, 233, 0.15);
    }

    /* Executive Brand Hero Banner */
    .brand-banner {
        position: relative;
        overflow: hidden;
        background: linear-gradient(120deg, #0F172A 0%, #172554 52%, #064E3B 100%);
        border: 1px solid rgba(56, 189, 248, 0.28);
        box-shadow: 0 12px 32px -12px rgba(15, 23, 42, 0.85), inset 0 1px 0 rgba(255, 255, 255, 0.08);
        color: #F8FAFC;
        padding: 18px 24px;
        border-radius: 16px;
        margin-bottom: 1.25rem;
        display: flex;
        flex-wrap: wrap;
        justify-content: space-between;
        align-items: center;
        gap: 12px;
    }

    .brand-banner h1 {
        margin: 0;
        font-size: 1.6rem;
        font-weight: 800;
        letter-spacing: -0.025em;
        background: linear-gradient(90deg, #FFFFFF 0%, #BAE6FD 65%, #6EE7B7 100%);
        -webkit-background-clip: text;
        -webkit-text-fill-color: transparent;
    }

    .brand-banner p {
        margin: 5px 0 0 0;
        font-size: 0.92rem;
        color: #CBD5E1;
    }

    .brand-pills {
        display: flex;
        gap: 8px;
        flex-wrap: wrap;
    }

    .pill-badge {
        background: rgba(15, 23, 42, 0.65);
        border: 1px solid rgba(148, 163, 184, 0.28);
        color: #E2E8F0;
        padding: 5px 11px;
        border-radius: 999px;
        font-size: 0.76rem;
        font-weight: 600;
        letter-spacing: 0.02em;
        backdrop-filter: blur(8px);
    }

    .pill-live {
        border-color: rgba(16, 185, 129, 0.50);
        color: #6EE7B7;
    }

    /* Glassmorphic KPI Metric Cards */
    [data-testid="stMetric"] {
        background: linear-gradient(155deg, rgba(30, 41, 59, 0.72), rgba(15, 23, 42, 0.88));
        border: 1px solid rgba(148, 163, 184, 0.18);
        border-top: 2px solid rgba(56, 189, 248, 0.65);
        border-radius: 14px;
        padding: 16px 18px;
        box-shadow: 0 8px 24px -10px rgba(0, 0, 0, 0.55);
        transition: transform 0.18s ease, border-color 0.18s ease, box-shadow 0.18s ease;
    }

    [data-testid="stMetric"]:hover {
        transform: translateY(-2px);
        border-color: rgba(56, 189, 248, 0.45);
        box-shadow: 0 14px 28px -10px rgba(56, 189, 248, 0.18);
    }

    [data-testid="stMetricLabel"] {
        font-size: 0.80rem !important;
        font-weight: 600 !important;
        text-transform: uppercase;
        letter-spacing: 0.045em;
        color: #94A3B8 !important;
    }

    [data-testid="stMetricValue"] {
        font-family: 'JetBrains Mono', 'Inter', monospace !important;
        font-size: 1.55rem !important;
        font-weight: 700 !important;
        font-variant-numeric: tabular-nums;
        color: #F8FAFC !important;
    }

    /* Headings & Section Dividers */
    h2, h3 {
        letter-spacing: -0.02em;
        color: #F8FAFC;
    }

    hr {
        border-color: rgba(148, 163, 184, 0.15) !important;
        margin: 1.25rem 0 !important;
    }

    /* Buttons */
    .stButton > button, .stDownloadButton > button {
        border-radius: 10px;
        font-weight: 600;
        border: 1px solid rgba(148, 163, 184, 0.25);
        transition: all 0.18s ease;
    }

    .stButton > button[kind="primary"], .stDownloadButton > button[kind="primary"] {
        background: linear-gradient(135deg, #0284C7 0%, #2563EB 55%, #059669 100%);
        border: none;
        color: #FFFFFF;
        box-shadow: 0 6px 18px -4px rgba(37, 99, 235, 0.45);
    }

    .stButton > button[kind="primary"]:hover {
        filter: brightness(1.09);
        transform: translateY(-1px);
        box-shadow: 0 10px 22px -4px rgba(56, 189, 248, 0.45);
    }

    /* Tabs */
    [data-baseweb="tab-list"] {
        gap: 8px;
        background: rgba(15, 23, 42, 0.65);
        padding: 6px;
        border-radius: 12px;
        border: 1px solid rgba(148, 163, 184, 0.14);
    }

    [data-baseweb="tab"] {
        border-radius: 8px !important;
        padding: 8px 16px !important;
        font-weight: 600 !important;
        color: #94A3B8 !important;
    }

    [aria-selected="true"][data-baseweb="tab"] {
        background: linear-gradient(90deg, rgba(56, 189, 248, 0.22), rgba(37, 99, 235, 0.22)) !important;
        color: #F8FAFC !important;
    }

    /* Tables & Containers */
    [data-testid="stDataFrame"], [data-testid="stForm"], [data-testid="stExpander"] {
        border-radius: 14px !important;
        border: 1px solid rgba(148, 163, 184, 0.16) !important;
        background: rgba(15, 23, 42, 0.55);
    }

    /* Plotly Chart Cards */
    [data-testid="stPlotlyChart"] {
        background: rgba(15, 23, 42, 0.52);
        border: 1px solid rgba(148, 163, 184, 0.15);
        border-radius: 14px;
        padding: 8px 10px 4px 10px;
    }

    /* Role Badge in Sidebar */
    .role-card {
        background: rgba(15, 23, 42, 0.78);
        border: 1px solid rgba(56, 189, 248, 0.28);
        border-radius: 12px;
        padding: 10px 12px;
        margin-bottom: 10px;
    }
    .role-card .u-name {
        font-weight: 700;
        color: #F8FAFC;
        font-size: 0.95rem;
    }
    .role-card .u-role {
        display: inline-block;
        margin-top: 4px;
        padding: 2px 9px;
        border-radius: 999px;
        font-size: 0.72rem;
        font-weight: 700;
        text-transform: uppercase;
        background: rgba(56, 189, 248, 0.18);
        color: #7DD3FC;
        border: 1px solid rgba(56, 189, 248, 0.35);
    }
    </style>
    """,
    unsafe_allow_html=True,
)


def _init_runtime() -> None:
    if "db_initialized" not in st.session_state:
        init_db()
        load_model_bundle()
        st.session_state["db_initialized"] = True
    if "auth_user" not in st.session_state:
        st.session_state["auth_user"] = {"username": "viewer", "role": "viewer"}


def _render_sidebar_auth() -> dict:
    with st.sidebar:
        st.markdown("### 💎 PricePulse Platform")
        current = st.session_state["auth_user"]
        st.markdown(
            f"""
            <div class="role-card">
                <div class="u-name">👤 {current['username']}</div>
                <span class="u-role">{current['role']}</span>
            </div>
            """,
            unsafe_allow_html=True,
        )

        with st.expander("Account Sign-In (RBAC)", expanded=False):
            uname = st.text_input("Username", value="admin", key="login_user")
            upass = st.text_input("Password", type="password", value="", key="login_pass")
            if st.button("Sign In", use_container_width=True, type="primary"):
                with session_scope() as db:
                    user = db.execute(select(User).where(User.username == uname.strip())).scalar_one_or_none()
                    if user and verify_password(upass, user.password_hash):
                        st.session_state["auth_user"] = {
                            "username": user.username,
                            "role": user.role,
                        }
                        st.success(f"Signed in as {user.username} ({user.role})")
                        st.rerun()
                    else:
                        st.error("Invalid credentials.")
            st.caption("Demo accounts: `admin/admin123`, `analyst/analyst123`, `viewer/viewer123`")

        st.divider()
        page = st.radio(
            "Navigation",
            [
                "Dashboard Overview",
                "Product Management",
                "AI Pricing Engine",
                "Demand Forecasting",
                "Competitor Intelligence",
                "Inventory Management",
                "Flash Sale Monitoring",
                "Reports",
                "Settings",
            ],
        )
        st.divider()
        st.caption("SQLite / PostgreSQL Ready · XGBoost & Random Forest")
    return {"page": page, "user": st.session_state["auth_user"]}


def main() -> None:
    _init_runtime()
    nav = _render_sidebar_auth()
    page = nav["page"]
    user = nav["user"]

    st.markdown(
        """
        <div class="brand-banner">
            <div>
                <h1>PricePulse — Adaptive Dynamic Pricing &amp; Revenue Optimization</h1>
                <p>AI-driven e-commerce pricing, demand forecasting, competitor intelligence &amp; inventory risk analytics</p>
            </div>
            <div class="brand-pills">
                <span class="pill-badge pill-live">● Engine Online</span>
                <span class="pill-badge">50,000+ SKUs</span>
                <span class="pill-badge">XGBoost + RF</span>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    if page == "Dashboard Overview":
        overview.render()
    elif page == "Product Management":
        products.render(user)
    elif page == "AI Pricing Engine":
        pricing.render(user)
    elif page == "Demand Forecasting":
        forecasting.render(user)
    elif page == "Competitor Intelligence":
        competitors.render(user)
    elif page == "Inventory Management":
        inventory.render(user)
    elif page == "Flash Sale Monitoring":
        flash_sales.render(user)
    elif page == "Reports":
        reports.render()
    elif page == "Settings":
        settings_page.render(user)


if __name__ == "__main__":
    main()
