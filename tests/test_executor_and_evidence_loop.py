from datetime import datetime, timedelta, timezone
import os
from types import SimpleNamespace
import psycopg
import pytest

import src.executor as executor_mod
from src.agents import MAX_EVIDENCE_LOOPS, run_reviewer_step
from src.state_machine import claim_incident_lease, transition_incident


class FakeAppsV1Api:
    def __init__(self, uid: str, live_rev: int, target_rev: int, deploy_name: str = "checkout-api"):
        self.uid = uid
        self.live_rev = live_rev
        self.target_rev = target_rev
        self.deploy_name = deploy_name
        self.patched_calls: list[dict] = []

    def read_namespaced_deployment(self, name: str, namespace: str):
        return SimpleNamespace(
            metadata=SimpleNamespace(
                uid=self.uid,
                annotations={"deployment.kubernetes.io/revision": str(self.live_rev)},
            )
        )

    def list_namespaced_replica_set(self, namespace: str, label_selector: str = ""):
        rs_target = SimpleNamespace(
            metadata=SimpleNamespace(
                name=f"{self.deploy_name}-rs-{self.target_rev}",
                owner_references=[SimpleNamespace(name=self.deploy_name)],
                annotations={"deployment.kubernetes.io/revision": str(self.target_rev)},
            ),
            spec=SimpleNamespace(
                template={
                    "metadata": {"labels": {"app": self.deploy_name, "version": "rev-prev"}},
                    "spec": {
                        "containers": [
                            {"name": self.deploy_name, "image": "ghcr.io/example/checkout-api:v1.2.0"}
                        ]
                    },
                }
            ),
        )
        return SimpleNamespace(items=[rs_target])

    def patch_namespaced_deployment(self, name: str, namespace: str, body: dict):
        self.patched_calls.append({"name": name, "namespace": namespace, "body": body})
        return SimpleNamespace(metadata=SimpleNamespace(name=name))


def _cleanup_incident(conn: psycopg.Connection, incident_id: str) -> None:
    try:
        conn.rollback()
    except Exception:
        pass
    with conn.cursor() as cur:
        cur.execute("DELETE FROM audit_log WHERE incident_id = %s", (incident_id,))
        cur.execute("DELETE FROM approvals WHERE incident_id = %s", (incident_id,))
        cur.execute("DELETE FROM incidents WHERE incident_id = %s", (incident_id,))
    conn.commit()


def test_execute_approved_rollback_and_idempotency(monkeypatch):
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        pytest.skip("DATABASE_URL is not set; skipping PostgreSQL integration test")

    incident_id = "inc-exec-rollback-001"
    approval_id = "appr-exec-rollback-001"
    worker_id = "executor-worker-1"
    uid = "uid-checkout-api-exec"
    now = datetime.now(timezone.utc)

    fake_api = FakeAppsV1Api(uid=uid, live_rev=5, target_rev=4)
    monkeypatch.setattr(executor_mod, "get_executor_apps_client", lambda namespace="prod-sim": fake_api)

    with psycopg.connect(db_url) as conn:
        _cleanup_incident(conn, incident_id)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO incidents (
                        incident_id, namespace, target_kind, target_name,
                        target_uid, observed_revision, previous_revision,
                        status, lease_owner, lease_expires_at
                    )
                    VALUES (
                        %s, 'prod-sim', 'Deployment', 'checkout-api',
                        %s, 5, 4,
                        'AWAITING_APPROVAL', %s, NOW() + INTERVAL '2 minutes'
                    )
                    """,
                    (incident_id, uid, worker_id),
                )
                cur.execute(
                    """
                    INSERT INTO approvals (
                        approval_id, incident_id, approved_by, action_tool,
                        namespace, deployment_name, deployment_uid,
                        observed_revision, target_revision, expires_at
                    )
                    VALUES (%s, %s, 'oncall-sre', 'rollback_deployment', 'prod-sim', 'checkout-api', %s, 5, 4, %s)
                    """,
                    (approval_id, incident_id, uid, now + timedelta(minutes=15)),
                )
            conn.commit()

            result = executor_mod.execute_approved_rollback(
                conn=conn,
                incident_id=incident_id,
                worker_id=worker_id,
                approval_id=approval_id,
            )
            assert result["status"] == "ALLOWED_EXECUTED"
            assert result["target_revision"] == 4
            assert len(fake_api.patched_calls) == 1
            assert fake_api.patched_calls[0]["body"]["spec"]["template"]["metadata"]["labels"]["version"] == "rev-prev"

            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status, reviewer_verdict, lease_owner FROM incidents WHERE incident_id = %s",
                    (incident_id,),
                )
                inc_row = cur.fetchone()
                assert inc_row == ("RESOLVED", "APPROVED_AND_EXECUTED", None)

                cur.execute(
                    "SELECT outcome FROM audit_log WHERE incident_id = %s ORDER BY audit_id ASC",
                    (incident_id,),
                )
                outcomes = [r[0] for r in cur.fetchall()]
                assert "ALLOWED_EXECUTED" in outcomes

            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE incidents
                    SET status = 'AWAITING_APPROVAL', lease_owner = %s, lease_expires_at = NOW() + INTERVAL '2 minutes'
                    WHERE incident_id = %s
                    """,
                    (worker_id, incident_id),
                )
            conn.commit()

            dup_result = executor_mod.execute_approved_rollback(
                conn=conn,
                incident_id=incident_id,
                worker_id=worker_id,
                approval_id=approval_id,
            )
            assert dup_result["status"] == "DUPLICATE_SUPPRESSED"
            assert len(fake_api.patched_calls) == 1
        finally:
            _cleanup_incident(conn, incident_id)


def test_execute_approved_rollback_target_mismatch_escalates(monkeypatch):
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        pytest.skip("DATABASE_URL is not set; skipping PostgreSQL integration test")

    incident_id = "inc-exec-mismatch-001"
    approval_id = "appr-exec-mismatch-001"
    worker_id = "executor-worker-2"
    uid = "uid-checkout-api-mismatch"
    now = datetime.now(timezone.utc)

    fake_api = FakeAppsV1Api(uid=uid, live_rev=6, target_rev=4)
    monkeypatch.setattr(executor_mod, "get_executor_apps_client", lambda namespace="prod-sim": fake_api)

    with psycopg.connect(db_url) as conn:
        _cleanup_incident(conn, incident_id)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO incidents (
                        incident_id, namespace, target_kind, target_name,
                        target_uid, observed_revision, previous_revision,
                        status, lease_owner, lease_expires_at
                    )
                    VALUES (
                        %s, 'prod-sim', 'Deployment', 'checkout-api',
                        %s, 5, 4,
                        'AWAITING_APPROVAL', %s, NOW() + INTERVAL '2 minutes'
                    )
                    """,
                    (incident_id, uid, worker_id),
                )
                cur.execute(
                    """
                    INSERT INTO approvals (
                        approval_id, incident_id, approved_by, action_tool,
                        namespace, deployment_name, deployment_uid,
                        observed_revision, target_revision, expires_at
                    )
                    VALUES (%s, %s, 'oncall-sre', 'rollback_deployment', 'prod-sim', 'checkout-api', %s, 5, 4, %s)
                    """,
                    (approval_id, incident_id, uid, now + timedelta(minutes=15)),
                )
            conn.commit()

            result = executor_mod.execute_approved_rollback(
                conn=conn,
                incident_id=incident_id,
                worker_id=worker_id,
                approval_id=approval_id,
            )
            assert result["status"] == "DENIED_TARGET_MISMATCH"
            assert len(fake_api.patched_calls) == 0

            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status, reviewer_verdict, lease_owner FROM incidents WHERE incident_id = %s",
                    (incident_id,),
                )
                assert cur.fetchone() == ("ESCALATED", "REJECTED_PREFLIGHT", None)
        finally:
            _cleanup_incident(conn, incident_id)


def test_needs_evidence_reentry_and_max_loops_escalation(monkeypatch):
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        pytest.skip("DATABASE_URL is not set; skipping PostgreSQL integration test")

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    incident_id = "inc-needs-evidence-reentry-001"
    uid = "uid-checkout-api-evidence"

    with psycopg.connect(db_url) as conn:
        _cleanup_incident(conn, incident_id)
        try:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO incidents (
                        incident_id, namespace, target_kind, target_name,
                        target_uid, observed_revision, previous_revision,
                        status, evidence_loops, lease_owner, lease_expires_at
                    )
                    VALUES (
                        %s, 'prod-sim', 'Deployment', 'checkout-api',
                        %s, 8, 7,
                        'REVIEWING', 0, 'reviewer-1', NOW() + INTERVAL '2 minutes'
                    )
                    """,
                    (incident_id, uid),
                )
            conn.commit()

            transition_incident(
                conn=conn,
                incident_id=incident_id,
                worker_id="reviewer-1",
                current_status="REVIEWING",
                next_status="NEEDS_EVIDENCE",
                reviewer_verdict="NEEDS_EVIDENCE",
                reviewer_notes="Need fresh pod logs after config check",
            )
            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE incidents SET evidence_loops = evidence_loops + 1 WHERE incident_id = %s",
                    (incident_id,),
                )
            conn.commit()

            claimed = claim_incident_lease(conn, worker_id="reviewer-2", expected_status="NEEDS_EVIDENCE")
            assert claimed is not None
            assert claimed["incident_id"] == incident_id
            assert claimed["evidence_loops"] == 1

            transition_incident(
                conn=conn,
                incident_id=incident_id,
                worker_id="reviewer-2",
                current_status="NEEDS_EVIDENCE",
                next_status="REVIEWING",
                reviewer_notes="Re-entered review with additional evidence",
            )

            with conn.cursor() as cur:
                cur.execute(
                    "UPDATE incidents SET evidence_loops = %s WHERE incident_id = %s",
                    (MAX_EVIDENCE_LOOPS, incident_id),
                )
            conn.commit()

            reviewed_id = run_reviewer_step(conn, worker_id="reviewer-esc-1")
            assert reviewed_id == incident_id

            with conn.cursor() as cur:
                cur.execute(
                    "SELECT status, evidence_loops FROM incidents WHERE incident_id = %s",
                    (incident_id,),
                )
                status, loops = cur.fetchone()
                assert status == "ESCALATED"
                assert loops >= MAX_EVIDENCE_LOOPS
        finally:
            _cleanup_incident(conn, incident_id)
