"""Recompute the triage from the log and grade /app/report.json field by field."""
import json, re
from collections import Counter

by_svc, codes = Counter(), Counter()
for line in open("/app/logs/app.log"):
    parts = line.split()
    if len(parts) > 2 and parts[1] == "ERROR":
        by_svc[re.search(r"\[(\w+)\]", line).group(1)] += 1
        codes[re.search(r"code=(\w+)", line).group(1)] += 1

scores = {"file_valid": 0.0, "counts_correct": 0.0, "top_code_correct": 0.0, "total_correct": 0.0}
try:
    r = json.load(open("/app/report.json"))
    scores["file_valid"] = 1.0
    scores["counts_correct"] = float({k: int(v) for k, v in r.get("errors_by_service", {}).items()} == dict(by_svc))
    scores["top_code_correct"] = float(r.get("most_common_error_code") == codes.most_common(1)[0][0])
    scores["total_correct"] = float(int(r.get("total_errors", -1)) == sum(by_svc.values()))
except Exception as e:
    print("report.json unreadable:", e)
scores["reward"] = 1.0 if all(v == 1.0 for v in scores.values()) else 0.0
print(json.dumps(scores))
json.dump(scores, open("/logs/verifier/reward.json", "w"))
