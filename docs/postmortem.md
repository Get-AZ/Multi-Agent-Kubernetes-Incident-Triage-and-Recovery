# Postmortem: Revision Drift & Evidence Loop Cap

## Summary
Hardened two safety risks surfaced during scenario testing (S2, S3, S5):
1. Stale-revision rollback risk when live Deployment revision advances after triage/approval.
2. Unbounded NEEDS_EVIDENCE review loops without a deterministic ceiling.

## Fixes & Verification
- Pre-flight live gate (src/state_machine.py, src/executor.py): validates UID, revision, target_revision, and TTL before patching; logs DENIED_TARGET_MISMATCH / DENIED_EXPIRED and escalates (verified by test_execute_approved_rollback_target_mismatch_escalates).
- Idempotency key (src/state_machine.py, src/executor.py, db/schema.sql): SHA-256 key + unique executed index suppresses duplicate rollbacks (verified by test_execute_approved_rollback_and_idempotency).
- Loop cap (src/agents.py): enforces MAX_EVIDENCE_LOOPS escalation (verified by test_needs_evidence_reentry_and_max_loops_escalation).
