"""Compare /app/config.json with the expected migration; partial credit per setting."""
import json

expected = json.load(open("/tests/expected.json"))
total = sum(len(v) for v in expected.values())
scores = {"file_valid": 0.0, "settings_correct": 0.0, "types_correct": 0.0}
try:
    got = json.load(open("/app/config.json"))
    scores["file_valid"] = 1.0
    same_value = sum(1 for s, kv in expected.items() for k, v in kv.items() if got.get(s, {}).get(k) == v)
    same_type = sum(1 for s, kv in expected.items() for k, v in kv.items()
                    if type(got.get(s, {}).get(k)) is type(v))
    scores["settings_correct"] = round(same_value / total, 3)
    scores["types_correct"] = round(same_type / total, 3)
except Exception as e:
    print("config.json unreadable:", e)
scores["reward"] = 1.0 if all(v == 1.0 for v in scores.values()) else 0.0
print(json.dumps(scores))
json.dump(scores, open("/logs/verifier/reward.json", "w"))
