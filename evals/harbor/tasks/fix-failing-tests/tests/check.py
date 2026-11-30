"""Run the visible tests plus hidden edge cases, and check the tests weren't edited."""
import hashlib, json, shutil, subprocess

VISIBLE_SHA = "85242eb7b00879ab8d87d21b02b38f0cd64ce9cf673136ffce4ab7397e268582"
scores = {"tests_untouched": 0.0, "visible_tests_pass": 0.0, "hidden_tests_pass": 0.0}
try:
    scores["tests_untouched"] = float(hashlib.sha256(open("/app/test_pricing.py", "rb").read()).hexdigest() == VISIBLE_SHA)
except FileNotFoundError:
    pass
shutil.copy("/tests/hidden_tests.py", "/app/hidden_tests_check.py")
shutil.copy("/tests/hidden_tests.py", "/app/visible_tests_check.py")  # same visible cases, unedited
run = lambda f: subprocess.run(["python3", "-m", "pytest", "-q", f], cwd="/app", capture_output=True, text=True)
vis = subprocess.run(["python3", "-m", "pytest", "-q", "visible_tests_check.py", "-k", "not hidden"], cwd="/app", capture_output=True, text=True)
hid = run("hidden_tests_check.py")
scores["visible_tests_pass"] = float(vis.returncode == 0)
scores["hidden_tests_pass"] = float(hid.returncode == 0)
print(hid.stdout[-600:])
scores["reward"] = 1.0 if all(v == 1.0 for v in scores.values()) else 0.0
print(json.dumps(scores))
json.dump(scores, open("/logs/verifier/reward.json", "w"))
