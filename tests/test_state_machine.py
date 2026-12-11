from datetime import datetime, timedelta, timezone
import os
import psycopg
import pytest
from pydantic import ValidationError

from src.state_machine import (
    EvidenceItem,
    HandoffPacket,
    ProposedAction,
    claim_incident_lease,
    compute_idempotency_key,
    transition_incident,
    validate_approval_before_execute,
)


def _sample_handoff(incident_id: str) -> HandoffPacket:
    return HandoffPacket(
        incident_id=incident_id,
        objective="Restore readiness for checkout-api in prod-sim",
        target_namespace="prod-sim",
        target_name="checkout-api",
        target_uid="a8f1c2d0-4b9e-41e2-9c11-001122334455",
        observed_revision=14,
        previous_revision=13,
        root_cause="Readiness probe failing on /readyz due to empty UPSTREAM_TIMEOUT_MS in revision 14",
        confidence=0.92,
        evidence=[
            EvidenceItem(
                source="k8s_events",
                ref="pod/checkout-api-7d9f8b-xk2lp",
                fact="Readiness probe failed: HTTP probe failed with statuscode: 503",
            ),
            EvidenceItem(
                source="pod_logs",
                ref="pod/checkout-api-7d9f8b-xk2lp",
                fact="level=error msg=\"config validation failed: UPSTREAM_TIMEOUT_MS unset\"",
            ),
        ],
        attempted_steps=[
            "get_deployment_status(prod-sim, checkout-api)",
            "get_recent_events(prod-sim, checkout-api)",
            "get_pod_logs(prod-sim, checkout-api-7d9f8b-xk2lp)",
        ],
        unresolved_questions=[],
        proposed_action=ProposedAction(
            tool="rollback_deployment",
            namespace="prod-sim",
            deployment="checkout-api",
            to_revision=13,
            verification_criteria="All replicas Ready == Desired within 60s and /readyz returns 200",
        ),
    )


def test_handoff_packet_and_idempotency_key():
    packet = _sample_handoff("inc-unit-001")
    assert packet.proposed_action.to_revision == 13

    key_a = compute_idempotency_key("inc-unit-001", packet.target_uid, 13)
    key_b = compute_idempotency_key("inc-unit-001", packet.target_uid, 13)
    key_c = compute_idempotency_key("inc-unit-002", packet.target_uid, 13)

    assert key_a == key_b
    assert key_a != key_c

    with pytest.raises(ValidationError):
        HandoffPacket(
            incident_id="inc-bad-conf",
            objective="Test invalid confidence",
            target_namespace="prod-sim",
            target_name="checkout-api",
            target_uid="uid-1",
            observed_revision=2,
            previous_revision=1,
            root_cause="test",
            confidence=1.5,
            evidence=[],
            attempted_steps=[],
            proposed_action=ProposedAction(
                tool="rollback_deployment",
                namespace="prod-sim",
                deployment="checkout-api",
                to_revision=1,
                verification_criteria="Ready",
            ),
        )


def test_approval_validation_rules():
    now = datetime(2026, 12, 9, 12, 0, 0, tzinfo=timezone.utc)
    uid = "uid-checkout-api"

    valid_approval = {
        "deployment_uid": uid,
        "observed_revision": 14,
        "target_revision": 13,
        "expires_at": now + timedelta(minutes=10),
    }
    ok, reason = validate_approval_before_execute(valid_approval, uid, 14, now=now)
    assert ok is True
    assert reason == "ALLOWED_EXECUTED"

    expired_approval = {
        **valid_approval,
        "expires_at": now - timedelta(seconds=1),
    }
    ok, reason = validate_approval_before_execute(expired_approval, uid, 14, now=now)
    assert ok is False
    assert reason == "DENIED_EXPIRED"

    ok, reason = validate_approval_before_execute(valid_approval, uid, 15, now=now)
    assert ok is False
    assert reason == "DENIED_TARGET_MISMATCH"

    ok, reason = validate_approval_before_execute(valid_approval, "uid-different", 14, now=now)
    assert ok is False
    assert reason == "DENIED_TARGET_MISMATCH"


def test_postgres_lease_crash_recovery_and_transition():
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        pytest.skip("DATABASE_URL is not set; skipping PostgreSQL integration test")

    incident_id = "inc-int-001"
    packet = _sample_handoff(incident_id)

    with psycopg.connect(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM audit_log WHERE incident_id = %s", (incident_id,))
            cur.execute("DELETE FROM approvals WHERE incident_id = %s", (incident_id,))
            cur.execute("DELETE FROM incidents WHERE incident_id = %s", (incident_id,))
            cur.execute(
                """
                INSERT INTO incidents (
                    incident_id, namespace, target_kind, target_name,
                    target_uid, observed_revision, previous_revision,
                    status, lease_owner, lease_expires_at
                )
                VALUES (
                    %s, 'prod-sim', 'Deployment', 'checkout-api',
                    %s, 14, 13,
                    'TRIAGING', 'worker-crashed', NOW() - INTERVAL '2 minutes'
                )
                """,
                (incident_id, packet.target_uid),
            )
        conn.commit()

        # Worker-2 should take over after expired lease from worker-crashed
        claimed = claim_incident_lease(conn, worker_id="worker-2", expected_status="TRIAGING")
        assert claimed is not None
        assert claimed["incident_id"] == incident_id
        assert claimed["lease_owner"] == "worker-2"

        # Another worker cannot claim while lease is active
        second_claim = claim_incident_lease(conn, worker_id="worker-3", expected_status="TRIAGING")
        assert second_claim is None

        # Stale worker cannot transition after lease was taken over
        with pytest.raises(RuntimeError):
            transition_incident(
                conn,
                incident_id=incident_id,
                worker_id="worker-crashed",
                current_status="TRIAGING",
                next_status="REVIEWING",
                handoff=packet,
            )

        # Active lease holder transitions cleanly to REVIEWING and saves handoff_json
        transition_incident(
            conn,
            incident_id=incident_id,
            worker_id="worker-2",
            current_status="TRIAGING",
            next_status="REVIEWING",
            handoff=packet,
        )

        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT status, lease_owner, handoff_json->>'root_cause'
                FROM incidents
                WHERE incident_id = %s
                """,
                (incident_id,),
            )
            row = cur.fetchone()

        assert row is not None
        assert row[0] == "REVIEWING"
        assert row[1] is None
        assert "UPSTREAM_TIMEOUT_MS" in row[2]

def test_max_evidence_loops_escalates(monkeypatch):
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        pytest.skip("DATABASE_URL is not set; skipping PostgreSQL integration test")

    from src.agents import MAX_EVIDENCE_LOOPS, run_reviewer_step

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)

    incident_id = "inc-loop-esc-001"
    packet = _sample_handoff(incident_id)
    packet.unresolved_questions = [
        "Confirm whether UPSTREAM_TIMEOUT_MS was removed from ConfigMap or Deployment env"
    ]

    with psycopg.connect(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM audit_log WHERE incident_id = %s", (incident_id,))
            cur.execute("DELETE FROM approvals WHERE incident_id = %s", (incident_id,))
            cur.execute("DELETE FROM incidents WHERE incident_id = %s", (incident_id,))
            cur.execute(
                """
                UPDATE incidents
                SET status = 'RESOLVED', lease_owner = NULL, lease_expires_at = NULL
                WHERE status = 'REVIEWING' AND incident_id <> %s
                """,
                (incident_id,),
            )
            cur.execute(
                """
                INSERT INTO incidents (
                    incident_id, namespace, target_kind, target_name,
                    target_uid, observed_revision, previous_revision,
                    status, evidence_loops, handoff_json
                )
                VALUES (
                    %s, 'prod-sim', 'Deployment', 'checkout-api',
                    %s, 14, 13,
                    'REVIEWING', %s, %s::jsonb
                )
                """,
                (
                    incident_id,
                    packet.target_uid,
                    MAX_EVIDENCE_LOOPS,
                    packet.model_dump_json(),
                ),
            )
        conn.commit()

        claimed_id = run_reviewer_step(conn, worker_id="reviewer-test-1")
        assert claimed_id == incident_id

        with conn.cursor() as cur:
            cur.execute(
                "SELECT status, evidence_loops FROM incidents WHERE incident_id = %s",
                (incident_id,),
            )
            row = cur.fetchone()

        assert row is not None
        assert row[0] == "ESCALATED"
        assert row[1] >= MAX_EVIDENCE_LOOPS


def test_below_max_evidence_loops_stays_needs_evidence(monkeypatch):
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        pytest.skip("DATABASE_URL is not set; skipping PostgreSQL integration test")

    from src.agents import MAX_EVIDENCE_LOOPS, run_reviewer_step
    from src.k8s_tools import get_deployment_snapshot

    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert MAX_EVIDENCE_LOOPS > 1

    live_snapshot = get_deployment_snapshot("prod-sim", "checkout-api")
    live_uid = live_snapshot["uid"]
    live_rev = int(live_snapshot["revision"])
    prev_rev = max(1, live_rev - 1)

    incident_id = "inc-loop-below-001"
    packet = _sample_handoff(incident_id)
    packet.target_uid = live_uid
    packet.observed_revision = live_rev
    packet.previous_revision = prev_rev
    packet.proposed_action.to_revision = prev_rev
    packet.unresolved_questions = [
        "Confirm whether UPSTREAM_TIMEOUT_MS was removed from ConfigMap or Deployment env"
    ]

    with psycopg.connect(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM audit_log WHERE incident_id = %s", (incident_id,))
            cur.execute("DELETE FROM approvals WHERE incident_id = %s", (incident_id,))
            cur.execute("DELETE FROM incidents WHERE incident_id = %s", (incident_id,))
            cur.execute(
                """
                UPDATE incidents
                SET status = 'RESOLVED', lease_owner = NULL, lease_expires_at = NULL
                WHERE status = 'REVIEWING' AND incident_id <> %s
                """,
                (incident_id,),
            )
            cur.execute(
                """
                INSERT INTO incidents (
                    incident_id, namespace, target_kind, target_name,
                    target_uid, observed_revision, previous_revision,
                    status, evidence_loops, handoff_json
                )
                VALUES (
                    %s, 'prod-sim', 'Deployment', 'checkout-api',
                    %s, %s, %s,
                    'REVIEWING', %s, %s::jsonb
                )
                """,
                (
                    incident_id,
                    live_uid,
                    live_rev,
                    prev_rev,
                    MAX_EVIDENCE_LOOPS - 1,
                    packet.model_dump_json(),
                ),
            )
        conn.commit()

        claimed_id = run_reviewer_step(conn, worker_id="reviewer-test-1")
        assert claimed_id == incident_id

        with conn.cursor() as cur:
            cur.execute(
                "SELECT status, evidence_loops FROM incidents WHERE incident_id = %s",
                (incident_id,),
            )
            row = cur.fetchone()

        assert row is not None
        assert row[0] == "NEEDS_EVIDENCE"
        assert row[1] < MAX_EVIDENCE_LOOPS
