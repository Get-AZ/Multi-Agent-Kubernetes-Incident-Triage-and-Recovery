# Multi-Agent Kubernetes Incident Triage and Recovery

Local harness for multi-agent Kubernetes incident investigation, human-in-the-loop approval gating, and guarded deployment recovery using Python, PostgreSQL, and a local kind cluster (prod-sim / checkout-api).

## Architecture

- Triage and Reviewer Agents (src/agents.py): Uses Gemini (gemini-3.5-flash-lite) to produce HandoffPacket findings and ReviewerDecision verdicts.
- State Machine and Lease Recovery (src/state_machine.py): Tracks incident states with worker leases and crash recovery in PostgreSQL.
- Guardrailed Executor (src/executor.py, src/k8s_tools.py, k8s/rbac.yaml): Validates approvals, target UIDs, revisions, RBAC, and idempotent audit_log entries.
- Automated Tests (tests/): Runs pytest checks across guardrails, state transitions, RBAC boundaries, and smoke roundtrips.

## Verify Local State

Run kubectl get deployments,pods -n prod-sim and python -m pytest -v.
