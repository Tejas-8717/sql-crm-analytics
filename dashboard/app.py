"""
CRM Dashboard (Streamlit)
Run from the project root:  streamlit run dashboard/app.py
"""
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

import db

st.set_page_config(page_title="CRM Dashboard", page_icon="📊", layout="wide")

SOURCES = ["website", "referral", "social_media", "email_campaign", "event", "cold_call", "other"]
STATUSES = ["new", "contacted", "qualified", "converted", "lost"]


# Cached reads (refresh every 60s, or immediately after a write)
@st.cache_data(ttl=60)
def load_kpis():
    return db.get_kpis()

@st.cache_data(ttl=60)
def load_funnel():
    return db.get_funnel()

@st.cache_data(ttl=60)
def load_monthly_revenue():
    return db.get_monthly_revenue()

@st.cache_data(ttl=60)
def load_pipeline():
    return db.get_pipeline_by_stage()

@st.cache_data(ttl=60)
def load_reps_performance():
    return db.get_rep_performance()

@st.cache_data(ttl=60)
def load_open_opps():
    return db.get_open_opportunities()

@st.cache_data(ttl=60)
def load_reps():
    return db.get_reps()

@st.cache_data(ttl=60)
def load_companies():
    return db.get_companies()

@st.cache_data(ttl=60)
def load_leads(status, source, owner_id, search):
    return db.get_leads(status, source, owner_id, search)

@st.cache_data(ttl=60)
def load_convertible_leads():
    return db.query_df("""
        SELECT lead_id, full_name, email, status
        FROM leads
        WHERE status IN ('new', 'contacted', 'qualified')
        ORDER BY created_at DESC
        LIMIT 200
    """)


def money(x):
    return f"${float(x):,.0f}"


# Check the database connection before drawing anything
try:
    kpis = load_kpis()
except Exception as e:
    st.error(f"Could not connect to the database: {e}")
    st.info("Check your .env file (DB_HOST, DB_USER, DB_PASSWORD, DB_NAME) and that MySQL is running.")
    st.stop()

st.sidebar.title("📊 CRM")
page = st.sidebar.radio("Go to", ["Overview", "Leads", "Opportunities", "Sales reps"])
if st.sidebar.button("🔄 Refresh data"):
    st.cache_data.clear()
    st.rerun()


# PAGE 1: OVERVIEW
if page == "Overview":
    st.title("Overview")

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Total leads", f"{int(kpis['total_leads']):,}")
    c2.metric("Lead conversion", f"{float(kpis['lead_conversion_pct']):.1f}%")
    c3.metric("Active customers", f"{int(kpis['active_customers']):,}")
    c4.metric("Won revenue", money(kpis["won_revenue"]))
    c5.metric("Open pipeline", money(kpis["open_pipeline"]))

    left, right = st.columns(2)

    with left:
        st.subheader("Conversion funnel")
        funnel = load_funnel()
        fig = go.Figure(go.Funnel(y=funnel["stage"], x=funnel["n"],
                                  textinfo="value+percent initial"))
        fig.update_layout(margin=dict(l=0, r=0, t=10, b=0), height=380)
        st.plotly_chart(fig, use_container_width=True)

    with right:
        st.subheader("Won revenue by month")
        monthly = load_monthly_revenue()
        fig = px.bar(monthly, x="month", y="revenue", hover_data=["deals_won"])
        fig.update_layout(margin=dict(l=0, r=0, t=10, b=0), height=380, xaxis_title=None)
        st.plotly_chart(fig, use_container_width=True)

    st.subheader("Pipeline by stage")
    pipe = load_pipeline()
    fig = px.bar(pipe, x="stage_name", y=["total_amount", "weighted_amount"], barmode="group",
                 labels={"value": "Amount", "variable": "", "stage_name": "Stage"})
    fig.update_layout(margin=dict(l=0, r=0, t=10, b=0), height=350)
    st.plotly_chart(fig, use_container_width=True)


# PAGE 2: LEADS (filters, add form, convert)
elif page == "Leads":
    st.title("Leads")
    reps = load_reps()
    rep_names = dict(zip(reps["user_id"], reps["full_name"]))

    tab_list, tab_add, tab_convert = st.tabs(["📋 All leads", "➕ Add lead", "🔁 Convert lead"])

    # ---- Table with filters ----
    with tab_list:
        f1, f2, f3, f4 = st.columns(4)
        status = f1.selectbox("Status", [None] + STATUSES, format_func=lambda x: "All" if x is None else x)
        source = f2.selectbox("Source", [None] + SOURCES, format_func=lambda x: "All" if x is None else x)
        owner = f3.selectbox("Owner", [None] + list(rep_names), format_func=lambda x: "All" if x is None else rep_names[x])
        search = f4.text_input("Search name or email")

        leads = load_leads(status, source, owner, search or None)
        st.caption(f"{len(leads)} leads shown (max 500)")
        st.dataframe(leads, use_container_width=True, hide_index=True)

    # ---- Add lead form ----
    with tab_add:
        with st.form("add_lead_form", clear_on_submit=True):
            a1, a2 = st.columns(2)
            full_name = a1.text_input("Full name *")
            email = a2.text_input("Email *")
            phone = a1.text_input("Phone")
            company_name = a2.text_input("Company")
            src = a1.selectbox("Source", SOURCES)
            owner_id = a2.selectbox("Owner", list(rep_names), format_func=lambda x: rep_names[x])
            submitted = st.form_submit_button("Add lead")

        if submitted:
            if not full_name.strip() or "@" not in email:
                st.error("Please enter a name and a valid email.")
            else:
                try:
                    new_id = db.add_lead(full_name, email, phone, company_name, src, owner_id)
                    st.cache_data.clear()
                    st.success(f"Lead #{new_id} added.")
                except ValueError as e:
                    st.error(str(e))

    # ---- Convert lead (calls the stored procedure) ----
    with tab_convert:
        st.write("Converts a lead into a **contact** and a **customer** in one all-or-nothing transaction.")
        convertible = load_convertible_leads()
        if convertible.empty:
            st.info("No leads available to convert.")
        else:
            labels = {int(r.lead_id): f"#{r.lead_id} - {r.full_name} ({r.status})"
                      for r in convertible.itertuples()}
            lead_id = st.selectbox("Lead", list(labels), format_func=lambda x: labels[x])

            companies = load_companies()
            company_names = dict(zip(companies["company_id"], companies["name"]))
            company_id = st.selectbox("Company", [None] + list(company_names),
                                      format_func=lambda x: "(none)" if x is None else company_names[x])
            job_title = st.text_input("Job title")

            if st.button("Convert to customer", type="primary"):
                try:
                    customer_id = db.convert_lead(lead_id, company_id, job_title or None)
                    st.cache_data.clear()
                    st.success(f"Done! New customer #{customer_id} created.")
                except ValueError as e:
                    st.error(f"Conversion failed: {e}")


# PAGE 3: OPPORTUNITIES
elif page == "Opportunities":
    st.title("Open opportunities")
    opps = load_open_opps()

    stages = ["All"] + sorted(opps["stage_name"].unique().tolist())
    stage = st.selectbox("Stage", stages)
    if stage != "All":
        opps = opps[opps["stage_name"] == stage]

    m1, m2 = st.columns(2)
    m1.metric("Deals shown", f"{len(opps):,}")
    m2.metric("Total value", money(opps["amount"].sum()))

    st.dataframe(opps, use_container_width=True, hide_index=True)


# PAGE 4: SALES REPS
elif page == "Sales reps":
    st.title("Sales rep performance")
    perf = load_reps_performance()

    fig = px.bar(perf.sort_values("revenue_won"), x="revenue_won", y="full_name", orientation="h",
                 labels={"revenue_won": "Won revenue", "full_name": ""})
    fig.update_layout(margin=dict(l=0, r=0, t=10, b=0), height=400)
    st.plotly_chart(fig, use_container_width=True)

    st.dataframe(perf, use_container_width=True, hide_index=True)