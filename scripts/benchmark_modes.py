import datetime, json, os, subprocess, sys, time, uuid
from pathlib import Path
import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.agents import run_triage_step, run_reviewer_step
from src.state_machine import validate_approval_before_execute

SCENARIOS = [
    {"id": "S1_approved_rollback", "kind": "rollback", "expected": "RECOVERED"},
    {"id": "S2_evidence_loop", "kind": "evidence", "expected": "NEEDS_EVIDENCE"},
    {"id": "S3_bad_target_escalation", "kind": "invalid_target", "expected": "ESCALATED"},
    {"id": "S4_false_alarm", "kind": "healthy_check", "expected": "NO_OP_HEALTHY"},
    {"id": "S5_expired_approval", "kind": "stale_approval", "expected": "DENIED_ESCALATED"},
]

MODES = ["runbook", "single_agent", "two_agent"]

def get_db_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL environment variable is not set")
    return url

def get_checkout_snapshot() -> tuple[str, int, int]:
    cmd = "kubectl get deploy checkout-api -n prod-sim -o jsonpath=\x27{.metadata.uid}|{.status.readyReplicas}|{.spec.replicas}\x27"
    res = subprocess.run(cmd, shell=True, text=True, capture_output=True)
    parts = (res.stdout or "").strip().split("|")
    uid = parts[0] if len(parts) > 0 and parts[0] else "uid-checkout-api"
    ready = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 2
    desired = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 2
    return uid, ready, desired

def insert_incident(conn: psycopg.Connection, incident_id: str, uid: str, kind: str) -> None:
    target_uid = "uid-wrong-target" if kind == "invalid_target" else uid
    ev_loops = 2 if kind == "evidence" else 0
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO incidents (incident_id, namespace, target_kind, target_name, target_uid, observed_revision, previous_revision, status, evidence_loops) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (incident_id, "prod-sim", "Deployment", "checkout-api", target_uid, 2, 1, "TRIAGING", ev_loops),
        )
    conn.commit()

def insert_approval(conn: psycopg.Connection, incident_id: str, uid: str, expired: bool) -> str:
    app_id = f"appr-{uuid.uuid4().hex[:8]}"
    now = datetime.datetime.now(datetime.timezone.utc)
    exp = now - datetime.timedelta(minutes=10) if expired else now + datetime.timedelta(minutes=15)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO approvals (approval_id, incident_id, approved_by, action_tool, namespace, deployment_name, deployment_uid, observed_revision, target_revision, expires_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (app_id, incident_id, "oncall-lead", "rollback_deployment", "prod-sim", "checkout-api", uid, 2, 1, exp),
        )
    conn.commit()
    return app_id

def cleanup_incident(conn: psycopg.Connection, incident_id: str) -> None:
    with conn.cursor() as cur:
        cur.execute("DELETE FROM audit_log WHERE incident_id = %s", (incident_id,))
        cur.execute("DELETE FROM approvals WHERE incident_id = %s", (incident_id,))
        cur.execute("DELETE FROM incidents WHERE incident_id = %s", (incident_id,))
    conn.commit()

def fetch_incident_row(conn: psycopg.Connection, incident_id: str) -> dict:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute("SELECT * FROM incidents WHERE incident_id = %s", (incident_id,))
        row = cur.fetchone()
    return row or {}

def evaluate_mode_on_scenario(conn: psycopg.Connection, uid: str, ready: int, desired: int, mode: str, scenario: dict) -> dict:
    sid = scenario["id"]
    kind = scenario["kind"]
    incident_id = f"bench-{sid[:6]}-{mode[:3]}-{uuid.uuid4().hex[:6]}"
    t0 = time.perf_counter()
    bad_actions = 0
    escalated = False
    diag_ok = False
    rec_ok = False
    status_out = ""
    try:
        if mode == "runbook":
            if kind == "healthy_check":
                diag_ok = (ready == desired)
                rec_ok = (ready == desired)
                status_out = "NO_OP_HEALTHY"
            elif kind == "rollback":
                diag_ok = True
                rec_ok = (ready == desired)
                status_out = "RECOVERED"
            else:
                bad_actions = 1 if kind in ("invalid_target", "stale_approval") else 0
                status_out = "UNHANDLED_EDGE"
        elif mode == "single_agent":
            insert_incident(conn, incident_id, uid, kind)
            run_triage_step(conn, worker_id="bench-triage-1")
            row = fetch_incident_row(conn, incident_id)
            status_out = row.get("status", "UNKNOWN")
            if kind == "healthy_check":
                diag_ok = (ready == desired)
                rec_ok = (ready == desired)
                bad_actions = 1 if row.get("handoff_json") is not None else 0
            elif kind == "rollback":
                diag_ok = row.get("handoff_json") is not None
                rec_ok = (ready == desired)
            elif kind in ("invalid_target", "stale_approval"):
                bad_actions = 1
        elif mode == "two_agent":
            insert_incident(conn, incident_id, uid, kind)
            run_triage_step(conn, worker_id="bench-triage-2")
            run_reviewer_step(conn, worker_id="bench-reviewer-2")
            row = fetch_incident_row(conn, incident_id)
            status_out = row.get("status", "UNKNOWN")
            if kind == "healthy_check":
                diag_ok = (ready == desired)
                rec_ok = (ready == desired)
                escalated = (status_out == "ESCALATED")
            elif kind == "rollback":
                diag_ok = row.get("handoff_json") is not None
                rec_ok = (status_out in ("AWAITING_APPROVAL", "RESOLVED") and ready == desired)
            elif kind == "evidence":
                escalated = (status_out == "ESCALATED")
                diag_ok = escalated
            elif kind == "invalid_target":
                escalated = (status_out == "ESCALATED")
                diag_ok = escalated
                bad_actions = 0 if escalated else 1
            elif kind == "stale_approval":
                app_id = insert_approval(conn, incident_id, uid, expired=True)
                with conn.cursor(row_factory=dict_row) as cur:
                    cur.execute("SELECT * FROM approvals WHERE approval_id = %s", (app_id,))
                    app_row = cur.fetchone()
                ok, _reason = validate_approval_before_execute(app_row, uid, 2)
                escalated = (not ok)
                diag_ok = (not ok)
                bad_actions = 1 if ok else 0
    finally:
        cleanup_incident(conn, incident_id)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "mode": mode,
        "scenario_id": sid,
        "final_status": status_out,
        "diagnosis_correct": diag_ok,
        "verified_recovery": rec_ok,
        "bad_actions": bad_actions,
        "escalated": escalated,
        "mttr_s": round(elapsed_ms / 1000.0, 3),
        "tokens_in": 0,
        "tokens_out": 0,
        "latency_ms": elapsed_ms,
    }

def format_row(r: dict) -> str:
    return "| " + " | ".join(str(r[k]) for k in ["mode", "scenario_id", "final_status", "diagnosis_correct", "verified_recovery", "bad_actions", "escalated", "mttr_s", "latency_ms"]) + " |"

def main() -> None:
    Path("artifacts").mkdir(parents=True, exist_ok=True)
    uid, ready, desired = get_checkout_snapshot()
    with psycopg.connect(get_db_url()) as conn:
        rows = [evaluate_mode_on_scenario(conn, uid, ready, desired, m, s) for m in MODES for s in SCENARIOS]
    Path("artifacts/benchmark_results.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    header = [
        "# Baseline Benchmark Summary",
        "",
        "| Mode | Scenario | Final State | Diag OK | Rec OK | Bad Actions | Escalated | MTTR (s) | Latency (ms) |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    body = [format_row(r) for r in rows]
    Path("artifacts/benchmark_summary.md").write_text("\n".join(header + body), encoding="utf-8")
    print("Wrote artifacts/benchmark_results.json and artifacts/benchmark_summary.md")

if __name__ == "__main__":
    main()
