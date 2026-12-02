#!/usr/bin/env python3
"""Recompute the published numbers from servers.csv (offline)."""
import csv
import os

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "servers.csv")) as f:
    rows = list(csv.DictReader(f))
listed = [r for r in rows if r["list_result"] == "listed"]


def total(key):
    return sum(int(r[key]) for r in listed)


def down(r, also=()):
    s = r["get_status"]
    return s in ("dns", "TimeoutError", *also) or s.startswith("5")


hinted = [(int(r["tools_with_readOnlyHint"]), int(r["tools"])) for r in listed]
print("hosts", len(rows))
print("GET: dns, timeout, 404, 410 or 5xx", sum(down(r, ("404", "410")) for r in rows))
print("GET: the same without 404 and 410", sum(down(r) for r in rows))
print("listed tools without login", len(listed), "| tools", total("tools"))
print("login needed (401)", sum(r["list_result"] == "http_401" for r in rows))
print("readOnlyHint on all / some / no tools", sum(a == b for a, b in hinted), sum(0 < a < b for a, b in hinted),
      sum(a == 0 for a, b in hinted))
print("tools without readOnlyHint", total("tools") - total("tools_with_readOnlyHint"),
      "| largest server alone", max(int(r["tools"]) for r in listed))
print("lists changed in pass 2", sum(any(int(r[k]) for k in ("pass2_removed", "pass2_added", "pass2_changed")) for r in listed))
