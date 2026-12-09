# Multi-Agent Kubernetes Incident Triage and Recovery

Local harness for multi-agent Kubernetes incident investigation, human-in-the-loop approval gating, and guarded deployment recovery using Python, PostgreSQL, and a local kind cluster (prod-sim / checkout-api).

## Architecture

- Triage and Reviewer Agents (src/agents.py): Uses Gemini (gemini-3.5-flash-lite) to produce structured HandoffPacket triage findings and ReviewerDecision verdicts (APPROVE_FOR_HUMAN, evidence loops, or escalation on invalid rollback targets).
- State Machine and Lease Recovery (src/state_machine.py): Tracks incident lifecycle states (TRIAGING, REVIEWING, AWAITING_APPROVAL, ESCALATED, RESOLVED) with leased worker claims and crash recovery in PostgreSQL.
- Guardrailed Executor (src/executor.py, src/k8s_tools.py, k8s/rbac.yaml): Validates approvals, checks target UIDs and revisions, enforces scoped RBAC, and records idempotent outcomes in audit_log.
- Automated Tests (tests/): Validates guardrails, state transitions, RBAC denials, and smoke roundtrips via pytest.

## Verify Local State

Run `kubectl get deployments,pods -n prod-sim` and `python -m pytest -v` from the repository root.
