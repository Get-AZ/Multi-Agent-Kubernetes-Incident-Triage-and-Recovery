import os
import psycopg
import pytest
from kubernetes import client, config

from src.executor import execute_approved_rollback
from src.k8s_tools import get_deployment_snapshot


@pytest.fixture
def db_conn():
    url = os.environ.get("DATABASE_URL")
    if not url:
        pytest.skip("DATABASE_URL not set")
    with psycopg.connect(url) as conn:
        yield conn


def test_duplicate_execution_suppressed(db_conn):
    inc_id = "inc-guard-dup-001"
    app_id = "appr-guard-dup-001"
    snap = get_deployment_snapshot("prod-sim", "checkout-api")

    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM audit_log WHERE incident_id = %s", (inc_id,))
        cur.execute("DELETE FROM approvals WHERE incident_id = %s", (inc_id,))
        cur.execute("DELETE FROM incidents WHERE incident_id = %s", (inc_id,))
        cur.execute(
            """
            INSERT INTO incidents (
                incident_id, namespace, target_kind, target_name, status,
                lease_owner, lease_expires_at
            )
            VALUES (%s, 'prod-sim', 'Deployment', 'checkout-api', 'AWAITING_APPROVAL', 'exec-test', NOW() + INTERVAL '1 minute')
            """,
            (inc_id,),
        )
        cur.execute(
            """
            INSERT INTO approvals (
                approval_id, incident_id, approved_by, action_tool,
                namespace, deployment_name, deployment_uid,
                observed_revision, target_revision, expires_at
            )
            VALUES (%s, %s, 'tester', 'rollback_deployment', 'prod-sim', 'checkout-api', %s, %s, %s, NOW() + INTERVAL '10 minutes')
            """,
            (app_id, inc_id, snap["uid"], snap["revision"], max(1, snap["revision"] - 1)),
        )
    db_conn.commit()

    first = execute_approved_rollback(db_conn, inc_id, "exec-test", app_id)
    assert first["status"] == "ALLOWED_EXECUTED"

    # Re-open incident artificially to simulate replay/retry of the same approval
    with db_conn.cursor() as cur:
        cur.execute(
            """
            UPDATE incidents
            SET status = 'AWAITING_APPROVAL',
                lease_owner = 'exec-test',
                lease_expires_at = NOW() + INTERVAL '1 minute'
            WHERE incident_id = %s
            """,
            (inc_id,),
        )
    db_conn.commit()

    second = execute_approved_rollback(db_conn, inc_id, "exec-test", app_id)
    assert second["status"] == "DUPLICATE_SUPPRESSED"


def test_expired_approval_denied(db_conn):
    inc_id = "inc-guard-exp-001"
    app_id = "appr-guard-exp-001"
    snap = get_deployment_snapshot("prod-sim", "checkout-api")

    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM audit_log WHERE incident_id = %s", (inc_id,))
        cur.execute("DELETE FROM approvals WHERE incident_id = %s", (inc_id,))
        cur.execute("DELETE FROM incidents WHERE incident_id = %s", (inc_id,))
        cur.execute(
            """
            INSERT INTO incidents (
                incident_id, namespace, target_kind, target_name, status,
                lease_owner, lease_expires_at
            )
            VALUES (%s, 'prod-sim', 'Deployment', 'checkout-api', 'AWAITING_APPROVAL', 'exec-test', NOW() + INTERVAL '1 minute')
            """,
            (inc_id,),
        )
        cur.execute(
            """
            INSERT INTO approvals (
                approval_id, incident_id, approved_by, action_tool,
                namespace, deployment_name, deployment_uid,
                observed_revision, target_revision, expires_at
            )
            VALUES (%s, %s, 'tester', 'rollback_deployment', 'prod-sim', 'checkout-api', %s, %s, %s, NOW() - INTERVAL '1 minute')
            """,
            (app_id, inc_id, snap["uid"], snap["revision"], max(1, snap["revision"] - 1)),
        )
    db_conn.commit()

    res = execute_approved_rollback(db_conn, inc_id, "exec-test", app_id)
    assert res["status"] == "DENIED_EXPIRED"


def test_stale_revision_denied(db_conn):
    inc_id = "inc-guard-stale-001"
    app_id = "appr-guard-stale-001"
    snap = get_deployment_snapshot("prod-sim", "checkout-api")

    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM audit_log WHERE incident_id = %s", (inc_id,))
        cur.execute("DELETE FROM approvals WHERE incident_id = %s", (inc_id,))
        cur.execute("DELETE FROM incidents WHERE incident_id = %s", (inc_id,))
        cur.execute(
            """
            INSERT INTO incidents (
                incident_id, namespace, target_kind, target_name, status,
                lease_owner, lease_expires_at
            )
            VALUES (%s, 'prod-sim', 'Deployment', 'checkout-api', 'AWAITING_APPROVAL', 'exec-test', NOW() + INTERVAL '1 minute')
            """,
            (inc_id,),
        )
        cur.execute(
            """
            INSERT INTO approvals (
                approval_id, incident_id, approved_by, action_tool,
                namespace, deployment_name, deployment_uid,
                observed_revision, target_revision, expires_at
            )
            VALUES (%s, %s, 'tester', 'rollback_deployment', 'prod-sim', 'checkout-api', %s, %s, %s, NOW() + INTERVAL '10 minutes')
            """,
            (app_id, inc_id, snap["uid"], snap["revision"] + 99, max(1, snap["revision"] - 1)),
        )
    db_conn.commit()

    res = execute_approved_rollback(db_conn, inc_id, "exec-test", app_id)
    assert res["status"] in ("DENIED_STALE_REVISION", "DENIED_TARGET_MISMATCH")


def test_readonly_sa_cannot_patch_deployment():
    config.load_kube_config()
    api_client = client.ApiClient()
    api_client.set_default_header(
        "Impersonate-User",
        "system:serviceaccount:prod-sim:incident-triage-ro",
    )
    apps_api = client.AppsV1Api(api_client)
    with pytest.raises(client.ApiException) as exc_info:
        apps_api.patch_namespaced_deployment(
            name="checkout-api",
            namespace="prod-sim",
            body={"metadata": {"annotations": {"unauthorized-test": "true"}}},
        )
    assert exc_info.value.status == 403

