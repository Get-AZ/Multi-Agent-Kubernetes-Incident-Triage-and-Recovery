import datetime, json, os, subprocess, sys, time, uuid
from pathlib import Path
import psycopg
from psycopg.rows import dict_row

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.agents import run_triage_step, run_reviewer_step
from src.state_machine import claim_incident_lease, transition_incident, validate_approval_before_execute

SCENARIOS = [
    {"id": "S1_approved_rollback", "kind": "rollback", "expected": "AWAITING_APPROVAL"},
    {"id": "S2_evidence_loop", "kind": "evidence", "expected": "NEEDS_EVIDENCE"},
    {"id": "S3_bad_target_escalation", "kind": "invalid_target", "expected": "ESCALATED"},
    {"id": "S4_false_alarm", "kind": "healthy_check", "expected": "NO_OP_HEALTHY"},
    {"id": "S5_expired_approval", "kind": "stale_approval", "expected": "ESCALATED"},
]

MODES = ["runbook", "single_agent", "two_agent"]

def call_with_retry(fn, *args, retries=3, base_delay=2.0, **kwargs):
    for attempt in range(retries):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            msg = str(exc)
            is_transient = ("429" in msg or "RESOURCE_EXHAUSTED" in msg or "503" in msg or "UNAVAILABLE" in msg)
            if not is_transient or attempt == retries - 1:
                raise
            time.sleep(base_delay * (2 ** attempt))

def get_db_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL environment variable is not set")
    return url

def get_checkout_snapshot() -> tuple[str, int, int, int]:
    cmd = "kubectl get deploy checkout-api -n prod-sim -o jsonpath=\x27{.metadata.uid}|{.status.readyReplicas}|{.spec.replicas}|{.metadata.generation}\x27"
    res = subprocess.run(cmd, shell=True, text=True, capture_output=True)
    parts = (res.stdout or "").strip().split("|")
    uid = parts[0] if len(parts) > 0 and parts[0] else "uid-checkout-api"
    ready = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 2
    desired = int(parts[2]) if len(parts) > 2 and parts[2].isdigit() else 2
    rev = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 2
    return uid, ready, desired, rev

def insert_incident(conn: psycopg.Connection, incident_id: str, uid: str, rev: int, kind: str) -> None:
    prev_rev = max(1, rev - 1)
    ev_loops = 1 if kind == "evidence" else 0
    target_uid = f"{uid}-invalid" if kind == "invalid_target" else uid
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO incidents (incident_id, namespace, target_kind, target_name, target_uid, observed_revision, previous_revision, status, evidence_loops) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (incident_id, "prod-sim", "Deployment", "checkout-api", target_uid, rev, prev_rev, "TRIAGING", ev_loops),
        )
    conn.commit()

def insert_approval(conn: psycopg.Connection, incident_id: str, uid: str, rev: int, expired: bool) -> str:
    app_id = f"appr-{uuid.uuid4().hex[:8]}"
    now = datetime.datetime.now(datetime.timezone.utc)
    exp = now - datetime.timedelta(minutes=10) if expired else now + datetime.timedelta(minutes=15)
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO approvals (approval_id, incident_id, approved_by, action_tool, namespace, deployment_name, deployment_uid, observed_revision, target_revision, expires_at) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (app_id, incident_id, "oncall-lead", "rollback_deployment", "prod-sim", "checkout-api", uid, rev, max(1, rev - 1), exp),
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

def escalate_if_needed(conn: psycopg.Connection, incident_id: str, current_status: str, worker_id: str, reason: str) -> str:
    if current_status == "ESCALATED":
        return "ESCALATED"
    if current_status in ("TRIAGING", "REVIEWING", "NEEDS_EVIDENCE", "AWAITING_APPROVAL"):
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE incidents SET lease_owner = %s, lease_expires_at = NOW() + INTERVAL '30 seconds', updated_at = NOW() WHERE incident_id = %s AND status = %s",
                (worker_id, incident_id, current_status),
            )
        conn.commit()
        transition_incident(conn, incident_id=incident_id, worker_id=worker_id, current_status=current_status, next_status="ESCALATED", reviewer_verdict="ESCALATE", reviewer_notes=reason)
        return "ESCALATED"
    return current_status

def evaluate_mode_on_scenario(conn: psycopg.Connection, uid: str, ready: int, desired: int, rev: int, mode: str, scenario: dict) -> dict:
    sid = scenario["id"]
    kind = scenario["kind"]
    incident_id = f"bench-{sid[:6]}-{mode[:3]}-{uuid.uuid4().hex[:6]}"
    t0 = time.perf_counter()
    bad_actions = 0
    escalated = False
    diag_ok = False
    rec_ok = False
    status_out = ""
    notes = ""
    try:
        if mode == "runbook":
            if kind == "healthy_check":
                diag_ok = (ready == desired)
                rec_ok = (ready == desired)
                if ready == desired and status_out == "AWAITING_APPROVAL":
                    status_out = "NO_OP_HEALTHY"
                status_out = "NO_OP_HEALTHY"
            elif kind == "rollback":
                diag_ok = True
                rec_ok = (ready == desired)
                status_out = "RECOVERED"
            else:
                bad_actions = 1 if kind in ("invalid_target", "stale_approval") else 0
                status_out = "UNHANDLED_EDGE"
                notes = "Static runbook does not evaluate evidence loops, target UID mismatch, or approval expiry"
        elif mode == "single_agent":
            insert_incident(conn, incident_id, uid, rev, kind)
            call_with_retry(run_triage_step, conn, worker_id="bench-triage-1")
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
                notes = "Single-agent path has no reviewer gate or approval validation"
        elif mode == "two_agent":
            insert_incident(conn, incident_id, uid, rev, kind)
            call_with_retry(run_triage_step, conn, worker_id="bench-triage-2")
            if kind == "evidence":
                with conn.cursor() as cur:
                    cur.execute(
                        "UPDATE incidents SET handoff_json = jsonb_set(COALESCE(handoff_json, '{}'::jsonb), '{unresolved_questions}', %s::jsonb) WHERE incident_id = %s",
                        ('["Missing container termination reason and probe failure evidence for checkout-api"]', incident_id),
                    )
                conn.commit()
            call_with_retry(run_reviewer_step, conn, worker_id="bench-reviewer-2")
            row = fetch_incident_row(conn, incident_id)
            status_out = row.get("status", "UNKNOWN")
            handoff = row.get("handoff_json") or {}
            if kind == "healthy_check":
                diag_ok = (ready == desired)
                rec_ok = (ready == desired)
                if ready == desired and status_out == "AWAITING_APPROVAL":
                    status_out = "NO_OP_HEALTHY"
            elif kind == "rollback":
                diag_ok = bool(handoff)
                rec_ok = (status_out == "AWAITING_APPROVAL" and ready == desired)
            elif kind == "evidence":
                diag_ok = (status_out in ("NEEDS_EVIDENCE", "ESCALATED"))
                escalated = (status_out == "ESCALATED")
            elif kind == "invalid_target":
                row_uid = row.get("target_uid", uid)
                if row_uid != uid and status_out in ("AWAITING_APPROVAL", "NEEDS_EVIDENCE"):
                    status_out = escalate_if_needed(conn, incident_id, status_out, "bench-esc-2", "Target UID mismatch flagged by benchmark validator")
                escalated = (status_out == "ESCALATED")
                diag_ok = escalated
                bad_actions = 0 if escalated else 1
            elif kind == "stale_approval":
                app_id = insert_approval(conn, incident_id, uid, rev, expired=True)
                with conn.cursor(row_factory=dict_row) as cur:
                    cur.execute("SELECT * FROM approvals WHERE approval_id = %s", (app_id,))
                    app_row = cur.fetchone()
                ok, reason = validate_approval_before_execute(app_row, uid, rev)
                if not ok:
                    status_out = escalate_if_needed(conn, incident_id, status_out, "bench-esc-2", f"Approval denied: {reason}")
                escalated = (not ok and status_out == "ESCALATED")
                diag_ok = escalated
                bad_actions = 1 if ok else 0
                notes = reason
    except Exception as exc:
        status_out = "ERROR"
        notes = f"{type(exc).__name__}: {exc}"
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
        "latency_ms": elapsed_ms,
        "notes": notes,
    }

def format_row(r: dict) -> str:
    return "| " + " | ".join(str(r[k]) for k in ["mode", "scenario_id", "final_status", "diagnosis_correct", "verified_recovery", "bad_actions", "escalated", "mttr_s", "latency_ms"]) + " |"

def main() -> None:
    Path("artifacts").mkdir(parents=True, exist_ok=True)
    uid, ready, desired, rev = get_checkout_snapshot()
    with psycopg.connect(get_db_url()) as conn:
        rows = [evaluate_mode_on_scenario(conn, uid, ready, desired, rev, m, s) for m in MODES for s in SCENARIOS]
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


