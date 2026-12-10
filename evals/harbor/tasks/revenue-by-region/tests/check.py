"""Grade /app/answer.json against totals recomputed from the input file. Writes a labeled reward."""
import csv, json

expected = {}
with open("/app/sales.csv") as f:
    for row in csv.DictReader(f):
        if not row["units"] or not row["unit_price"]:
            continue
        region = row["region"].strip().title()
        expected[region] = expected.get(region, 0.0) + int(row["units"]) * float(row["unit_price"])
expected = {k: round(v, 2) for k, v in expected.items()}
top = max(expected, key=expected.get)

scores = {"file_valid": 0.0, "totals_correct": 0.0, "top_region_correct": 0.0}
try:
    answer = json.load(open("/app/answer.json"))
    scores["file_valid"] = 1.0
    got = answer.get("revenue_by_region", {})
    correct = sum(1 for k, v in expected.items() if abs(float(got.get(k, -1)) - v) <= 0.01)
    scores["totals_correct"] = correct / len(expected) if set(got) == set(expected) else correct / (len(expected) + 1)
    scores["top_region_correct"] = 1.0 if answer.get("top_region") == top else 0.0
except Exception as e:
    print("answer.json unreadable:", e)

scores["reward"] = 1.0 if all(v == 1.0 for v in scores.values()) else 0.0
print(json.dumps(scores))
json.dump(scores, open("/logs/verifier/reward.json", "w"))
