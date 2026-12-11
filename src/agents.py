import json
import os
from typing import Literal
from google import genai
from google.genai import types
from pydantic import BaseModel, Field
import psycopg

from src.k8s_tools import (
    get_deployment_snapshot,
    get_pod_diagnostics,
    get_recent_events,
)
from src.state_machine import (
    EvidenceItem,
    HandoffPacket,
    ProposedAction,
    claim_incident_lease,
    transition_incident,
)

MAX_EVIDENCE_LOOPS = 2


class ReviewerDecision(BaseModel):
    verdict: Literal["APPROVE_FOR_HUMAN", "NEEDS_EVIDENCE", "ESCALATE"]
    notes: str
    missing_evidence_questions: list[str] = Field(default_factory=list)


def _gemini_api_key() -> str | None:
    return os.environ.get("GOOGLE_API_KEY") or os.environ.get("GEMINI_API_KEY")


def _get_gemini_client() -> genai.Client:
    api_key = _gemini_api_key()
    if not api_key:
        raise RuntimeError("Set GOOGLE_API_KEY or GEMINI_API_KEY to use Gemini")
    return genai.Client(api_key=api_key)


def _deterministic_handoff(
    incident_id: str,
    snapshot: dict,
    pods: list[dict],
    events: list[dict],
) -> HandoffPacket:
    obs_rev = int(snapshot["revision"])
    prev_rev = max(1, obs_rev - 1)
    evidence: list[EvidenceItem] = []

    for pod in pods:
        if not pod.get("ready", False):
            evidence.append(
                EvidenceItem(
                    source="pod_diagnostics",
                    ref=f"pod/{pod['pod_name']}",
                    fact=f"phase={pod.get('phase')} ready=False logs_tail={pod.get('logs_tail', '')[:200]}",
                )
            )

    for ev in events[:5]:
        evidence.append(
            EvidenceItem(
                source="k8s_events",
                ref=f"{ev.get('kind', 'Event')}/{ev.get('name', 'unknown')}",
                fact=f"{ev.get('reason', '')}: {ev.get('message', '')}",
            )
        )

    if not evidence:
        evidence.append(
            EvidenceItem(
                source="deployment_snapshot",
                ref=f"deployment/{snapshot['name']}",
                fact=f"replicas={snapshot['replicas']} ready_replicas={snapshot['ready_replicas']}",
            )
        )

    unready_count = sum(1 for p in pods if not p.get("ready", False))
    root_cause = (
        f"{unready_count} pod(s) not ready on {snapshot['name']} at revision {obs_rev}; "
        f"rolling back to revision {prev_rev} is the safest bounded recovery action."
    )

    return HandoffPacket(
        incident_id=incident_id,
        objective=f"Restore healthy readiness for {snapshot['name']} in {snapshot['namespace']}",
        target_namespace=snapshot["namespace"],
        target_name=snapshot["name"],
        target_uid=snapshot["uid"],
        observed_revision=obs_rev,
        previous_revision=prev_rev,
        root_cause=root_cause,
        confidence=0.88 if unready_count > 0 else 0.55,
        evidence=evidence,
        attempted_steps=[
            "get_deployment_snapshot",
            "get_pod_diagnostics",
            "get_recent_events",
        ],
        unresolved_questions=[],
        proposed_action=ProposedAction(
            tool="rollback_deployment",
            namespace=snapshot["namespace"],
            deployment=snapshot["name"],
            to_revision=prev_rev,
            verification_criteria="Deployment revision updates and pods become Ready",
        ),
    )


def _deterministic_review(packet: HandoffPacket, live_snapshot: dict) -> ReviewerDecision:
    live_uid = live_snapshot["uid"]
    live_rev = int(live_snapshot["revision"])

    if packet.target_uid != live_uid or packet.observed_revision != live_rev:
        return ReviewerDecision(
            verdict="ESCALATE",
            notes="Handoff target UID or revision does not match live cluster state",
        )

    if packet.proposed_action.to_revision >= live_rev:
        return ReviewerDecision(
            verdict="ESCALATE",
            notes="Proposed rollback revision is not strictly prior to live revision",
        )

    if packet.unresolved_questions:
        return ReviewerDecision(
            verdict="NEEDS_EVIDENCE",
            notes="Handoff has unresolved evidence questions before human approval",
            missing_evidence_questions=list(packet.unresolved_questions),
        )

    return ReviewerDecision(
        verdict="APPROVE_FOR_HUMAN",
        notes=f"Verified live revision {live_rev} and bounded rollback to {packet.proposed_action.to_revision}",
    )


def _clean_json_text(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def run_triage_step(
    conn: psycopg.Connection,
    worker_id: str = "triage-worker-1",
    model: str = "gemini-3.5-flash-lite",
) -> str | None:
    claimed = claim_incident_lease(conn, worker_id=worker_id, expected_status="TRIAGING")
    if not claimed:
        return None

    incident_id = claimed["incident_id"]
    namespace = claimed["namespace"]
    target_name = claimed["target_name"]

    snapshot = get_deployment_snapshot(namespace, target_name)
    pods = get_pod_diagnostics(namespace, label_selector=f"app={target_name}")
    events = get_recent_events(namespace, limit=15)

    if not _gemini_api_key():
        packet = _deterministic_handoff(incident_id, snapshot, pods, events)
    else:
        schema_json = json.dumps(HandoffPacket.model_json_schema(), indent=2)
        prompt = f"""
You are a read-only Kubernetes Incident Triage worker.
Analyze the live cluster diagnostics for incident {incident_id} and output JSON strictly matching this JSON Schema:

{schema_json}

Incident row:
{json.dumps(claimed, default=str)}

Deployment snapshot:
{json.dumps(snapshot, default=str)}

Pod diagnostics:
{json.dumps(pods, default=str)}

Recent namespace events:
{json.dumps(events, default=str)}

Rules:
- Only state facts directly supported by the diagnostics above.
- Set observed_revision to snapshot["revision"] and previous_revision to max(1, snapshot["revision"] - 1).
- Set target_uid to snapshot["uid"].
- Each item in "evidence" MUST be an object with keys: "source", "ref", "fact".
- "proposed_action" MUST be an object with keys: "tool", "namespace", "deployment", "to_revision", "verification_criteria".
- For a rollout readiness/startup failure, set proposed_action.tool = "rollback_deployment" and proposed_action.to_revision = previous_revision.
"""
        client = _get_gemini_client()
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0,
                response_mime_type="application/json",
            ),
        )
        raw_text = _clean_json_text(response.text or "")
        packet = HandoffPacket.model_validate_json(raw_text)

    transition_incident(
        conn=conn,
        incident_id=incident_id,
        worker_id=worker_id,
        current_status="TRIAGING",
        next_status="REVIEWING",
        handoff=packet,
    )
    return incident_id


def run_reviewer_step(
    conn: psycopg.Connection,
    worker_id: str = "reviewer-worker-1",
    model: str = "gemini-3.5-flash-lite",
) -> str | None:
    claimed = claim_incident_lease(conn, worker_id=worker_id, expected_status="REVIEWING")
    if not claimed:
        return None

    incident_id = claimed["incident_id"]
    handoff_raw = claimed.get("handoff_json")
    if not handoff_raw:
        transition_incident(
            conn=conn,
            incident_id=incident_id,
            worker_id=worker_id,
            current_status="REVIEWING",
            next_status="ESCALATED",
            reviewer_verdict="ESCALATE",
            reviewer_notes="Missing handoff_json payload",
        )
        return incident_id

    packet = HandoffPacket.model_validate(handoff_raw)
    live_snapshot = get_deployment_snapshot(packet.target_namespace, packet.target_name)

    if not _gemini_api_key():
        decision = _deterministic_review(packet, live_snapshot)
    else:
        decision_schema_json = json.dumps(ReviewerDecision.model_json_schema(), indent=2)
        prompt = f"""
You are a strict Kubernetes Incident Reviewer auditing a Triage HandoffPacket.
Check consistency between the handoff packet and live deployment state, evidence quality, and rollback safety.
Output JSON strictly matching this JSON Schema:

{decision_schema_json}

HandoffPacket:
{packet.model_dump_json(indent=2)}

Live Deployment Snapshot:
{json.dumps(live_snapshot, default=str)}

Evidence loops completed so far: {claimed["evidence_loops"]} (max allowed: {MAX_EVIDENCE_LOOPS})

Review rules:
- If packet.unresolved_questions is non-empty or required diagnostic evidence is missing/ambiguous, choose verdict="NEEDS_EVIDENCE" (when evidence_loops < max allowed) or "ESCALATE" (when evidence_loops >= max allowed) instead of "APPROVE_FOR_HUMAN".
"""
        client = _get_gemini_client()
        response = client.models.generate_content(
            model=model,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0,
                response_mime_type="application/json",
            ),
        )
        raw_text = _clean_json_text(response.text or "")
        decision = ReviewerDecision.model_validate_json(raw_text)

    if decision.verdict == "APPROVE_FOR_HUMAN":
        next_status = "AWAITING_APPROVAL"
    elif decision.verdict == "NEEDS_EVIDENCE" and claimed["evidence_loops"] < MAX_EVIDENCE_LOOPS:
        next_status = "NEEDS_EVIDENCE"
    else:
        next_status = "ESCALATED"

    transition_incident(
        conn=conn,
        incident_id=incident_id,
        worker_id=worker_id,
        current_status="REVIEWING",
        next_status=next_status,
        reviewer_verdict=decision.verdict,
        reviewer_notes=decision.notes,
    )
    return incident_id
