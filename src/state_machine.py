from datetime import datetime, timezone
import hashlib
import json
from typing import Literal
from pydantic import BaseModel, Field
import psycopg
from psycopg.rows import dict_row


class EvidenceItem(BaseModel):
    source: str
    ref: str
    fact: str


class ProposedAction(BaseModel):
    tool: Literal["rollback_deployment"]
    namespace: str
    deployment: str
    to_revision: int
    verification_criteria: str


class HandoffPacket(BaseModel):
    incident_id: str
    handoff_version: int = 1
    objective: str
    target_namespace: str
    target_name: str
    target_uid: str
    observed_revision: int
    previous_revision: int
    root_cause: str
    confidence: float = Field(ge=0.0, le=1.0)
    evidence: list[EvidenceItem]
    attempted_steps: list[str]
    unresolved_questions: list[str] = Field(default_factory=list)
    proposed_action: ProposedAction


ALLOWED_TRANSITIONS: dict[str, set[str]] = {
    "TRIAGING": {"REVIEWING", "ESCALATED"},
    "REVIEWING": {"AWAITING_APPROVAL", "NEEDS_EVIDENCE", "ESCALATED"},
    "NEEDS_EVIDENCE": {"REVIEWING", "ESCALATED"},
    "AWAITING_APPROVAL": {"EXECUTING", "ESCALATED"},
    "EXECUTING": {"VERIFYING", "FAILED_VERIFICATION"},
    "VERIFYING": {"RESOLVED", "FAILED_VERIFICATION"},
}


def compute_idempotency_key(
    incident_id: str, deployment_uid: str, target_revision: int
) -> str:
    raw = f"{incident_id}:{deployment_uid}:{target_revision}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def claim_incident_lease(
    conn: psycopg.Connection,
    worker_id: str,
    expected_status: str,
    lease_seconds: int = 30,
) -> dict | None:
    sql = """
    WITH candidate AS (
        SELECT incident_id
        FROM incidents
        WHERE status = %s
          AND (lease_expires_at IS NULL OR lease_expires_at < NOW())
        ORDER BY updated_at ASC
        LIMIT 1
        FOR UPDATE SKIP LOCKED
    )
    UPDATE incidents i
    SET lease_owner = %s,
        lease_expires_at = NOW() + (%s * INTERVAL '1 second'),
        updated_at = NOW()
    FROM candidate
    WHERE i.incident_id = candidate.incident_id
    RETURNING i.*;
    """
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(sql, (expected_status, worker_id, lease_seconds))
        row = cur.fetchone()
    conn.commit()
    return row


def transition_incident(
    conn: psycopg.Connection,
    incident_id: str,
    worker_id: str,
    current_status: str,
    next_status: str,
    handoff: HandoffPacket | None = None,
    reviewer_verdict: str | None = None,
    reviewer_notes: str | None = None,
) -> None:
    if next_status not in ALLOWED_TRANSITIONS.get(current_status, set()):
        raise ValueError(f"Invalid transition: {current_status} -> {next_status}")

    handoff_payload = handoff.model_dump_json() if handoff else None
    sql = """
    UPDATE incidents
    SET status = %s,
        handoff_json = COALESCE(%s::jsonb, handoff_json),
        reviewer_verdict = COALESCE(%s, reviewer_verdict),
        reviewer_notes = COALESCE(%s, reviewer_notes),
        lease_owner = NULL,
        lease_expires_at = NULL,
        updated_at = NOW()
    WHERE incident_id = %s
      AND status = %s
      AND lease_owner = %s;
    """
    with conn.cursor() as cur:
        cur.execute(
            sql,
            (
                next_status,
                handoff_payload,
                reviewer_verdict,
                reviewer_notes,
                incident_id,
                current_status,
                worker_id,
            ),
        )
        if cur.rowcount != 1:
            raise RuntimeError(
                f"Lease lost or state changed for {incident_id} held by {worker_id}"
            )
    conn.commit()


def validate_approval_before_execute(
    approval: dict,
    live_uid: str,
    live_revision: int,
    now: datetime | None = None,
) -> tuple[bool, str]:
    current_time = now or datetime.now(timezone.utc)
    if current_time >= approval["expires_at"]:
        return False, "DENIED_EXPIRED"
    if approval["deployment_uid"] != live_uid or approval["observed_revision"] != live_revision:
        return False, "DENIED_TARGET_MISMATCH"
    if approval["target_revision"] != live_revision - 1:
        return False, "DENIED_TARGET_MISMATCH"
    return True, "ALLOWED_EXECUTED"