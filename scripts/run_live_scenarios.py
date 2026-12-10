import json, subprocess, sys, time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import src.agents as agents
import src.state_machine as sm
import src.executor as executor

def run_cmd(cmd: str) -> dict:
    res = subprocess.run(cmd, shell=True, text=True, capture_output=True)
    return {"cmd": cmd, "rc": res.returncode, "out": res.stdout.strip(), "err": res.stderr.strip()}

def main() -> None:
    report = {"timestamp": time.time(), "scenarios": {}}
    t0 = time.perf_counter()
    s1_pods = run_cmd("kubectl get pods -n prod-sim -o wide")
    report["scenarios"]["S1"] = {"pods": s1_pods, "elapsed_s": round(time.perf_counter() - t0, 3)}
    t0 = time.perf_counter()
    s2_events = run_cmd("kubectl get events -n prod-sim --sort-by=.lastTimestamp | tail -n 15")
    report["scenarios"]["S2"] = {"events": s2_events, "elapsed_s": round(time.perf_counter() - t0, 3)}
    t0 = time.perf_counter()
    s3_rollout = run_cmd("kubectl rollout status deployment/checkout-api -n prod-sim --timeout=30s")
    report["scenarios"]["S3"] = {"rollout": s3_rollout, "elapsed_s": round(time.perf_counter() - t0, 3)}
    Path("artifacts/live_runs.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("Wrote artifacts/live_runs.json")

if __name__ == "__main__":
    main()
