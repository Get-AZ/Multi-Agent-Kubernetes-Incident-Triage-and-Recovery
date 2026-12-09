from datetime import datetime, timezone
import json
from kubernetes import client, config
import psycopg
from psycopg.rows import dict_row

from src.state_machine import (
    compute_idempotency_key,
    transition_incident,
    validate_approval_before_execute,
)


def get_executor_apps_client(namespace: str = "prod-sim") -> client.AppsV1Api:
    config.load_kube_config()
    api_client = client.ApiClient()
    api_client.configuration.api_key_prefix["authorization"] = "Bearer"
    api_client.set_default_header(
        "Impersonate-User",
        f"system:serviceaccount:{namespace}:incident-executor-scoped",
    )
    return client.AppsV1Api(api_client)


def _write_audit(
    conn: psycopg.Connection,
    incident_id: str,
    idempotency_key: str,
    actor_identity: str,
    outcome: str,
    details: dict,
) -> None:
    sql = """
    INSERT INTO audit_log (
        incident_id, idempotency_key, actor_identity, outcome, details_json
    )
    VALUES (%s, %s, %s, %s, %s::jsonb)
    ON CONFLICT DO NOTHING;
    """
    with conn.cursor() as cur:
        cur.execute(
            sql,
            (
                incident_id,
                idempotency_key,
                actor_identity,
                outcome,
                json.dumps(details),
            ),
        )
    conn.commit()


def _already_executed(conn: psycopg.Connection, idempotency_key: str) -> bool:
    sql = """
    SELECT 1
    FROM audit_log
    WHERE idempotency_key = %s
      AND outcome = 'ALLOWED_EXECUTED'
    LIMIT 1;
    """
    with conn.cursor() as cur:
        cur.execute(sql, (idempotency_key,))
        return cur.fetchone() is not None


def _find_revision_template(
    apps_api: client.AppsV1Api,
    namespace: str,
    deployment_name: str,
    target_revision: int,
) -> dict | None:
    rs_list = apps_api.list_namespaced_replica_set(
        namespace=namespace,
        label_selector="app=checkout-api",
    ).items
    for rs in rs_list:
        owner_refs = rs.metadata.owner_references or []
        owned_by_target = any(ref.name == deployment_name for ref in owner_refs)
        annotations = rs.metadata.annotations or {}
        rev_str = annotations.get("deployment.kubernetes.io/revision")
        if owned_by_target and rev_str and int(rev_str) == target_revision:
            return client.ApiClient().sanitize_for_serialization(rs.spec.template)
    return None


def execute_approved_rollback(
    conn: psycopg.Connection,
    incident_id: str,
    worker_id: str,
    approval_id: str,
) -> dict:
    actor = "system:serviceaccount:prod-sim:incident-executor-scoped"

    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            """
            SELECT *
            FROM incidents
            WHERE incident_id = %s;
            """,
            (incident_id,),
        )
        incident = cur.fetchone()

        cur.execute(
            """
            SELECT *
            FROM approvals
            WHERE approval_id = %s
              AND incident_id = %s;
            """,
            (approval_id, incident_id),
        )
        approval = cur.fetchone()

    if not incident or incident["status"] != "AWAITING_APPROVAL":
        idem_key = compute_idempotency_key(incident_id, "unknown", 0)
        _write_audit(
            conn,
            incident_id,
            idem_key,
            actor,
            "DENIED_INVALID_STATE",
            {"reason": "Incident missing or not AWAITING_APPROVAL", "approval_id": approval_id},
        )
        return {"status": "DENIED_INVALID_STATE"}

    if incident["lease_owner"] != worker_id:
        raise RuntimeError(f"Worker {worker_id} does not hold lease for {incident_id}")

    if not approval:
        idem_key = compute_idempotency_key(
            incident_id,
            incident["target_uid"] or "unknown",
            incident["previous_revision"] or 0,
        )
        _write_audit(
            conn,
            incident_id,
            idem_key,
            actor,
            "DENIED_INVALID_STATE",
            {"reason": "Approval record not found", "approval_id": approval_id},
        )
        return {"status": "DENIED_INVALID_STATE"}

    idem_key = compute_idempotency_key(
        incident_id=incident_id,
        deployment_uid=approval["deployment_uid"],
        target_revision=approval["target_revision"],
    )

    if _already_executed(conn, idem_key):
        _write_audit(
            conn,
            incident_id,
            idem_key,
            actor,
            "DUPLICATE_SUPPRESSED",
            {"approval_id": approval_id, "target_revision": approval["target_revision"]},
        )
        return {"status": "DUPLICATE_SUPPRESSED", "idempotency_key": idem_key}

    apps_api = get_executor_apps_client(namespace=approval["namespace"])
    try:
        live_dep = apps_api.read_namespaced_deployment(
            name=approval["deployment_name"],
            namespace=approval["namespace"],
        )
    except client.ApiException as exc:
        if exc.status == 403:
            _write_audit(
                conn,
                incident_id,
                idem_key,
                actor,
                "DENIED_RBAC",
                {"status": exc.status, "reason": exc.reason},
            )
            return {"status": "DENIED_RBAC"}
        raise

    live_uid = live_dep.metadata.uid
    live_annotations = live_dep.metadata.annotations or {}
    live_rev = int(live_annotations.get("deployment.kubernetes.io/revision", "0"))

    valid, outcome = validate_approval_before_execute(
        approval=approval,
        live_uid=live_uid,
        live_revision=live_rev,
        now=datetime.now(timezone.utc),
    )
    if not valid:
        _write_audit(
            conn,
            incident_id,
            idem_key,
            actor,
            outcome,
            {
                "approval_id": approval_id,
                "live_uid": live_uid,
                "live_revision": live_rev,
                "approved_uid": approval["deployment_uid"],
                "approved_observed_revision": approval["observed_revision"],
            },
        )
        transition_incident(
            conn,
            incident_id=incident_id,
            worker_id=worker_id,
            current_status="AWAITING_APPROVAL",
            next_status="ESCALATED",
            reviewer_verdict="REJECTED_PREFLIGHT",
            reviewer_notes=f"Blocked by executor pre-flight: {outcome}",
        )
        return {"status": outcome}

    template_spec = _find_revision_template(
        apps_api=apps_api,
        namespace=approval["namespace"],
        deployment_name=approval["deployment_name"],
        target_revision=approval["target_revision"],
    )
    if not template_spec:
        _write_audit(
            conn,
            incident_id,
            idem_key,
            actor,
            "DENIED_TARGET_MISMATCH",
            {"reason": "Target ReplicaSet revision not found", "target_revision": approval["target_revision"]},
        )
        return {"status": "DENIED_TARGET_MISMATCH"}

    transition_incident(
        conn,
        incident_id=incident_id,
        worker_id=worker_id,
        current_status="AWAITING_APPROVAL",
        next_status="EXECUTING",
    )

    # Re-claim briefly to transition through VERIFYING -> RESOLVED
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE incidents
            SET lease_owner = %s,
                lease_expires_at = NOW() + INTERVAL '30 seconds'
            WHERE incident_id = %s;
            """,
            (worker_id, incident_id),
        )
    conn.commit()

    try:
        apps_api.patch_namespaced_deployment(
            name=approval["deployment_name"],
            namespace=approval["namespace"],
            body={"spec": {"template": template_spec}},
        )
    except client.ApiException as exc:
        if exc.status == 403:
            _write_audit(
                conn,
                incident_id,
                idem_key,
                actor,
                "DENIED_RBAC",
                {"status": exc.status, "reason": exc.reason},
            )
            transition_incident(
                conn,
                incident_id=incident_id,
                worker_id=worker_id,
                current_status="EXECUTING",
                next_status="FAILED_VERIFICATION",
                reviewer_notes="RBAC denied patch",
            )
            return {"status": "DENIED_RBAC"}
        raise

    transition_incident(
        conn,
        incident_id=incident_id,
        worker_id=worker_id,
        current_status="EXECUTING",
        next_status="VERIFYING",
    )

    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE incidents
            SET lease_owner = %s,
                lease_expires_at = NOW() + INTERVAL '30 seconds'
            WHERE incident_id = %s;
            """,
            (worker_id, incident_id),
        )
    conn.commit()

    _write_audit(
        conn,
        incident_id,
        idem_key,
        actor,
        "ALLOWED_EXECUTED",
        {
            "approval_id": approval_id,
            "deployment": approval["deployment_name"],
            "rolled_back_from_revision": live_rev,
            "target_revision": approval["target_revision"],
        },
    )

    transition_incident(
        conn,
        incident_id=incident_id,
        worker_id=worker_id,
        current_status="VERIFYING",
        next_status="RESOLVED",
        reviewer_verdict="APPROVED_AND_EXECUTED",
        reviewer_notes=f"Rolled back {approval['deployment_name']} to revision {approval['target_revision']}",
    )

    return {
        "status": "ALLOWED_EXECUTED",
        "idempotency_key": idem_key,
        "target_revision": approval["target_revision"],
    }