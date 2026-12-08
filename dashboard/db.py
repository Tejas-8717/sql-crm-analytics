"""
Data layer for the CRM dashboard.

Rules followed in this file:
  * Credentials come from environment variables / Streamlit secrets - never hardcoded
  * Every value that comes from a user goes in as a %s PARAMETER, never into the SQL string
"""
import os
from contextlib import contextmanager
from decimal import Decimal

import mysql.connector
from mysql.connector import pooling
import pandas as pd
from dotenv import load_dotenv

load_dotenv()   # local development: reads the .env file in the project root

_pool = None    # created lazily, once per process


# Connection handling
def _config(key, default=None):
    """Read a setting from env vars first, then Streamlit secrets (for deployment)."""
    value = os.getenv(key)
    if value is not None:
        return value
    try:
        import streamlit as st
        return st.secrets.get(key, default)
    except Exception:
        return default


def _get_pool():
    global _pool
    if _pool is None:
        _pool = pooling.MySQLConnectionPool(
            pool_name="crm_pool",
            pool_size=5,
            host=_config("DB_HOST", "localhost"),
            port=int(_config("DB_PORT", 3306)),
            user=_config("DB_USER", "root"),
            password=_config("DB_PASSWORD", ""),
            database=_config("DB_NAME", "crm_db"),
        )
    return _pool


@contextmanager
def get_conn():
    """Borrow a connection from the pool and always give it back."""
    conn = _get_pool().get_connection()
    try:
        yield conn
    finally:
        conn.close()    # for a pooled connection this returns it to the pool


# Generic helpers
def query_df(sql, params=None):
    """Run a SELECT and return a pandas DataFrame (Decimal columns become float)."""
    with get_conn() as conn:
        cur = conn.cursor(dictionary=True)
        cur.execute(sql, params or ())
        rows = cur.fetchall()
        cur.close()
    df = pd.DataFrame(rows)
    for col in df.columns:
        non_null = df[col].dropna()
        if len(non_null) and isinstance(non_null.iloc[0], Decimal):
            df[col] = df[col].astype(float)
    return df


def _execute(sql, params=None):
    """Run an INSERT/UPDATE/DELETE, commit, and return the new row id."""
    with get_conn() as conn:
        cur = conn.cursor()
        try:
            cur.execute(sql, params or ())
            conn.commit()
            return cur.lastrowid
        except Exception:
            conn.rollback()
            raise
        finally:
            cur.close()


# Dashboard reads
def get_kpis():
    """Headline numbers as a dict."""
    df = query_df("""
        SELECT
          (SELECT COUNT(*) FROM leads)                                   AS total_leads,
          (SELECT COUNT(*) FROM customers WHERE status = 'active')       AS active_customers,
          (SELECT COALESCE(SUM(amount), 0) FROM v_sales_pipeline
            WHERE is_won = TRUE)                                         AS won_revenue,
          (SELECT COALESCE(SUM(amount), 0) FROM v_sales_pipeline
            WHERE is_closed = FALSE)                                     AS open_pipeline,
          (SELECT ROUND(100 * SUM(status = 'converted') / COUNT(*), 1)
             FROM leads)                                                 AS lead_conversion_pct
    """)
    return df.iloc[0].to_dict()


def get_pipeline_by_stage():
    return query_df("""
        SELECT s.stage_name,
               COUNT(o.opp_id)                    AS opps,
               COALESCE(SUM(o.amount), 0)         AS total_amount,
               ROUND(COALESCE(SUM(o.amount * s.win_probability / 100), 0), 2) AS weighted_amount
        FROM opportunity_stages s
        LEFT JOIN opportunities o ON o.stage_id = s.stage_id
        GROUP BY s.stage_id, s.stage_name, s.stage_order
        ORDER BY s.stage_order
    """)


def get_funnel():
    return query_df("""
        WITH f AS (
            SELECT
              (SELECT COUNT(*) FROM leads) AS leads_total,
              (SELECT COUNT(*) FROM contacts WHERE lead_id IS NOT NULL) AS contacts_from_leads,
              (SELECT COUNT(*) FROM customers cu
                 JOIN contacts c ON c.contact_id = cu.contact_id
                WHERE c.lead_id IS NOT NULL) AS customers_from_leads,
              (SELECT COUNT(DISTINCT cu.customer_id) FROM customers cu
                 JOIN contacts c           ON c.contact_id  = cu.contact_id
                 JOIN opportunities o      ON o.customer_id = cu.customer_id
                 JOIN opportunity_stages s ON s.stage_id    = o.stage_id
                WHERE c.lead_id IS NOT NULL AND s.is_won = TRUE) AS won_customers
        )
        SELECT 1 AS step, 'Leads' AS stage, leads_total AS n FROM f
        UNION ALL SELECT 2, 'Contacts',  contacts_from_leads  FROM f
        UNION ALL SELECT 3, 'Customers', customers_from_leads FROM f
        UNION ALL SELECT 4, 'Won a deal', won_customers       FROM f
        ORDER BY step
    """)


def get_monthly_revenue():
    return query_df("SELECT * FROM v_monthly_revenue ORDER BY month")


def get_rep_performance():
    return query_df("SELECT * FROM v_rep_performance ORDER BY revenue_won DESC")


def get_open_opportunities(limit=200):
    return query_df("""
        SELECT opp_id, title, customer_name, company, stage_name,
               amount, weighted_amount, close_date, owner
        FROM v_sales_pipeline
        WHERE is_closed = FALSE
        ORDER BY amount DESC
        LIMIT %s
    """, (int(limit),))


def get_leads(status=None, source=None, owner_id=None, search=None, limit=500):
    """Filtered leads. Each filter is optional; values are passed as parameters."""
    sql = """
        SELECT l.lead_id, l.full_name, l.email, l.phone, l.company_name,
               l.source, l.status, u.full_name AS owner, l.created_at
        FROM leads l
        LEFT JOIN users u ON u.user_id = l.owner_id
        WHERE 1 = 1
    """
    params = []
    if status:
        sql += " AND l.status = %s"
        params.append(status)
    if source:
        sql += " AND l.source = %s"
        params.append(source)
    if owner_id:
        sql += " AND l.owner_id = %s"
        params.append(int(owner_id))
    if search:
        sql += " AND (l.full_name LIKE %s OR l.email LIKE %s)"
        params += [f"%{search}%", f"%{search}%"]
    sql += " ORDER BY l.created_at DESC LIMIT %s"
    params.append(int(limit))
    return query_df(sql, params)


def get_reps():
    return query_df("SELECT user_id, full_name FROM users WHERE role = 'rep' ORDER BY full_name")


def get_companies():
    return query_df("SELECT company_id, name FROM companies ORDER BY name")


# Writes
def add_lead(full_name, email, phone, company_name, source, owner_id):
    """Insert a new lead and return its id."""
    try:
        return _execute(
            """INSERT INTO leads (full_name, email, phone, company_name, source, owner_id)
               VALUES (%s, %s, %s, %s, %s, %s)""",
            (full_name.strip(), email.strip().lower(), phone or None,
             company_name or None, source, owner_id),
        )
    except mysql.connector.IntegrityError as e:
        if e.errno == 1062:     # duplicate key
            raise ValueError("A lead with this email already exists.") from e
        raise


def convert_lead(lead_id, company_id=None, job_title=None):
    """Call the stored procedure; returns the new customer_id."""
    with get_conn() as conn:
        cur = conn.cursor()
        try:
            result = cur.callproc("convert_lead_to_customer",
                                  (int(lead_id), company_id, job_title, 0))
            conn.commit()
            return result[3]    # the OUT parameter p_customer_id
        except mysql.connector.Error as e:
            conn.rollback()
            raise ValueError(e.msg) from e     # e.g. "Lead is already converted"
        finally:
            cur.close()