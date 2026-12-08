"""
Quick check that the data layer works.
Run from the project root:  python scripts/check_db.py
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "dashboard"))
import db   # noqa: E402

print("1) KPIs")
print(db.get_kpis(), "\n")

print("2) Pipeline by stage")
print(db.get_pipeline_by_stage().to_string(index=False), "\n")

print("3) Funnel")
print(db.get_funnel().to_string(index=False), "\n")

print("4) Rep performance")
print(db.get_rep_performance().to_string(index=False), "\n")

print("5) Leads: status=qualified, search='an' (first 5)")
print(db.get_leads(status="qualified", search="an", limit=5)[["lead_id", "full_name", "status"]]
      .to_string(index=False), "\n")

print("6) Injection test: this search text must be treated as plain text")
evil = "x' OR '1'='1"
print("   rows returned:", len(db.get_leads(search=evil)), "(expected 0)\n")

print("All read checks finished.")