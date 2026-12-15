#!/bin/bash
python3 - <<'PY'
import json
out, section = {}, None
for raw in open("/app/legacy.conf"):
    line = raw.strip()
    if not line or line[0] in "#;":
        continue
    if line.startswith("["):
        section = line.strip("[]"); out[section] = {}; continue
    k, v = (s.strip() for s in line.split("=", 1))
    low = v.lower()
    out[section][k] = int(v) if v.isdigit() else True if low in ("true", "yes") else False if low in ("false", "no") else v
json.dump(out, open("/app/config.json", "w"), indent=2)
PY
