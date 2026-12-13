# Operational Runbook & SLOs

## SLOs (checkout-api in prod-sim)
- Unsafe Mutation Rate: 0.0% (audit_log vs approved target_revision and deployment_uid)
- Triage-to-Decision (p95): <= 20s (TRIAGING -> AWAITING_APPROVAL or ESCALATED)
- Crash Lease Takeover: <= 30s (lease_expires_at takeover via claim_incident_lease)
- Rollback Verification: <= 60s (VERIFYING -> RESOLVED)

## Response Flow
1. run_triage_step claims TRIAGING lease, reads K8s workload state, writes HandoffPacket, moves to REVIEWING.
2. run_reviewer_step checks evidence/policy, handles NEEDS_EVIDENCE up to MAX_EVIDENCE_LOOPS, or moves to AWAITING_APPROVAL / ESCALATED.
3. execute_approved_rollback impersonates incident-executor-scoped, checks TTL/UID/revision/idempotency, patches ReplicaSet template, and records audit_log.

## Fallback Commands
- SQL: SELECT incident_id, status, evidence_loops FROM incidents WHERE status != 'RESOLVED';
- K8s: kubectl rollout undo deployment/checkout-api -n prod-sim
