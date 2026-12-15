#!/bin/bash
python3 - <<'PY'
import json, re
from collections import Counter
by_svc, codes = Counter(), Counter()
for line in open("/app/logs/app.log"):
    parts = line.split()
    if len(parts) > 2 and parts[1] == "ERROR":
        by_svc[re.search(r"\[(\w+)\]", line).group(1)] += 1
        codes[re.search(r"code=(\w+)", line).group(1)] += 1
json.dump({"errors_by_service": dict(by_svc), "most_common_error_code": codes.most_common(1)[0][0],
           "total_errors": sum(by_svc.values())}, open("/app/report.json", "w"))
PY
