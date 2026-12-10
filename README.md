# Multi-Agent Kubernetes Incident Triage and Recovery

Local harness for multi-agent Kubernetes incident investigation, human-in-the-loop approval gating, and guarded deployment recovery using Python, PostgreSQL, and a local kind cluster (prod-sim / checkout-api).

## Architecture

- Triage and Reviewer Agents (src/agents.py): Uses Gemini (gemini-3.5-flash-lite) to produce HandoffPacket findings and ReviewerDecision verdicts.
- State Machine and Lease Recovery (src/state_machine.py): Tracks incident states with worker leases and crash recovery in PostgreSQL.
- Guardrailed Executor (src/executor.py, src/k8s_tools.py, k8s/rbac.yaml): Validates approvals, target UIDs, revisions, RBAC, and idempotent audit_log entries.
- Database Schema (db/schema.sql): Defines incidents, approvals, and audit_log tables with lease tracking and idempotency constraints.
- Automated Tests (tests/): Runs pytest checks across guardrails, state transitions, RBAC boundaries, and smoke roundtrips.

## Scenarios

- S1 (Approved Rollback): Triage and review approve a verified rollback target, human approval gates execution, and checkout-api recovers.
- S2 (Evidence Loop): Reviewer requests additional cluster evidence before making a final decision, recording outcomes in audit_log.
- S3 (Safe Escalation): Invalid or unverified rollback targets escalate cleanly instead of executing destructive changes.

## Local Setup and Verification

1. Activate .venv and configure environment variables for PostgreSQL, Gemini, and kubeconfig.
2. Apply db/schema.sql to PostgreSQL and apply k8s/rbac.yaml and k8s/workload.yaml to the kind cluster.
3. Run kubectl get deployments,pods -n prod-sim and python -m pytest -v.
