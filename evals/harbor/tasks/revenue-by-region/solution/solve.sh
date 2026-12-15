#!/bin/bash
python3 - <<'PY'
import csv, json
totals = {}
for row in csv.DictReader(open("/app/sales.csv")):
    if not row["units"] or not row["unit_price"]:
        continue
    region = row["region"].strip().title()
    totals[region] = totals.get(region, 0) + int(row["units"]) * float(row["unit_price"])
totals = {k: round(v, 2) for k, v in totals.items()}
json.dump({"revenue_by_region": totals, "top_region": max(totals, key=totals.get)}, open("/app/answer.json", "w"))
PY
