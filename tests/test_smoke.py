from datetime import datetime, timedelta, timezone
import os
import psycopg
from src.state_machine import (
    EvidenceItem,
    HandoffPacket,
    ProposedAction,
    claim_incident_lease,
    transition_incident,
    validate_approval_before_execute,
)


def test_lease_and_handoff_roundtrip():
    db_url = os.environ["DATABASE_URL"]
    incident_id = "inc-smoke-001"

    with psycopg.connect(db_url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM audit_log WHERE incident_id = %s", (incident_id,))
            cur.execute("DELETE FROM approvals WHERE incident_id = %s", (incident_id,))
            cur.execute("DELETE FROM incidents WHERE incident_id = %s", (incident_id,))
            cur.execute(
                """
                INSERT INTO incidents (
                    incident_id, namespace, target_kind, target_name,
                    target_uid, observed_revision, previous_revision, status
                )
                VALUES (%s, 'prod-sim', 'Deployment', 'checkout-api', 'uid-123', 2, 1, 'TRIAGING')
                """,
                (incident_id,),
            )
        conn.commit()

        claimed = claim_incident_lease(conn, worker_id="worker-1", expected_status="TRIAGING")
        assert claimed is not None
        assert claimed["incident_id"] == incident_id
        assert claimed["lease_owner"] == "worker-1"

        packet = HandoffPacket(
            incident_id=incident_id,
            objective="Restore readiness for checkout-api",
            target_namespace="prod-sim",
            target_name="checkout-api",
            target_uid="uid-123",
            observed_revision=2,
            previous_revision=1,
            root_cause="UPSTREAM_TIMEOUT_MS missing",
            confidence=0.9,
            evidence=[
                EvidenceItem(
                    source="k8s_events",
                    ref="pod/checkout-api-test",
                    fact="Readiness probe failed with 503",
                )
            ],
            attempted_steps=["get_deployment_status"],
            proposed_action=ProposedAction(
                tool="rollback_deployment",
                namespace="prod-sim",
                deployment="checkout-api",
                to_revision=1,
                verification_criteria="All replicas ready",
            ),
        )

        transition_incident(
            conn,
            incident_id=incident_id,
            worker_id="worker-1",
            current_status="TRIAGING",
            next_status="REVIEWING",
            handoff=packet,
        )

        with conn.cursor() as cur:
            cur.execute("SELECT status, lease_owner FROM incidents WHERE incident_id = %s", (incident_id,))
            row = cur.fetchone()
        assert row == ("REVIEWING", None)

        ok, code = validate_approval_before_execute(
            approval={
                "deployment_uid": "uid-123",
                "observed_revision": 2,
                "target_revision": 1,
                "expires_at": datetime.now(timezone.utc) + timedelta(minutes=10),
            },
            live_uid="uid-123",
            live_revision=2,
        )
        assert ok is True
        assert code == "ALLOWED_EXECUTED"