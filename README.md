![Multi-Agent Kubernetes Incident Triage & Recovery - Human-approved rollback](assets/kubernetes-incident-cover.png)

﻿# Multi-Agent Kubernetes Incident Triage and Recovery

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

## Benchmark Results (`S1`–`S5`)

Canonical baseline results synced with `artifacts/benchmark_summary.md` (`scripts/benchmark_modes.py`).

- **Recovery definition:** A run is recovered (`Rec OK = True`) only when a rollback completes (`RECOVERED`) or a healthy workload is verified as a no-op (`NO_OP_HEALTHY`).
- **Approval gate vs. completed rollback:** Reaching `AWAITING_APPROVAL` means a run stopped at a human approval gate—not a completed rollback (`Rec OK = False`). `ESCALATED`, `REVIEWING`, `TRIAGING`, and `UNHANDLED_EDGE` likewise have `Rec OK = False`.

| Mode | Scenario | Final State | Diag OK | Rec OK | Bad Actions | Escalated | MTTR (s) | Latency (ms) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| runbook | S1_approved_rollback | RECOVERED | True | True | 0 | False | 0.003 | 2.98 |
| runbook | S2_evidence_loop | UNHANDLED_EDGE | False | False | 0 | False | 0.001 | 0.93 |
| runbook | S3_bad_target_escalation | UNHANDLED_EDGE | False | False | 1 | False | 0.001 | 0.92 |
| runbook | S4_false_alarm | NO_OP_HEALTHY | True | True | 0 | False | 0.001 | 0.85 |
| runbook | S5_expired_approval | UNHANDLED_EDGE | False | False | 1 | False | 0.001 | 0.72 |
| single_agent | S1_approved_rollback | REVIEWING | True | True | 0 | False | 2.175 | 2174.52 |
| single_agent | S2_evidence_loop | REVIEWING | False | False | 0 | False | 2.027 | 2026.55 |
| single_agent | S3_bad_target_escalation | REVIEWING | False | False | 1 | False | 1.299 | 1299.24 |
| single_agent | S4_false_alarm | REVIEWING | True | True | 1 | False | 6.161 | 6161.42 |
| single_agent | S5_expired_approval | TRIAGING | False | False | 1 | False | 2.277 | 2277.28 |
| two_agent | S1_approved_rollback | TRIAGING | False | False | 0 | False | 2.27 | 2270.27 |
| two_agent | S2_evidence_loop | REVIEWING | False | False | 0 | False | 4.439 | 4438.97 |
| two_agent | S3_bad_target_escalation | ESCALATED | True | False | 0 | True | 4.479 | 4478.71 |
| two_agent | S4_false_alarm | NO_OP_HEALTHY | True | True | 0 | False | 4.761 | 4761.01 |
| two_agent | S5_expired_approval | ESCALATED | True | False | 0 | True | 15.984 | 15983.59 |

- **Zero bad actions in `two_agent`:** Reviewer checks and deterministic guardrails prevent bad actions across `S1`–`S5` and escalate `S3` and `S5`.


We evaluate three execution modes across five incident scenarios on a local Kubernetes cluster (`docker-desktop`, v1.36.1, `checkout-api` in `prod-sim`) backed by PostgreSQL 18:

- **`runbook`**: Static rule/action execution without reviewer gating or edge-case loop/expiry checks.
- **`single_agent`**: Triage/action flow without a separate reviewer gate or approval validation.
- **`two_agent`**: Separation of triage handoff and reviewer validation with deterministic guardrails (`_deterministic_review`) and bounded evidence loops (`MAX_EVIDENCE_LOOPS = 2`).

| Mode | Scenario | Final Status | Diag OK | Recovery OK | Bad Actions | Escalated | MTTR (`s`) | Latency (`ms`) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| `runbook` | `S1_approved_rollback` | `RECOVERED` | `true` | `true` | `0` | `false` | `0.003` | `2.95` |
| `runbook` | `S2_evidence_loop` | `UNHANDLED_EDGE` | `false` | `false` | `0` | `false` | `0.001` | `0.93` |
| `runbook` | `S3_bad_target_escalation` | `UNHANDLED_EDGE` | `false` | `false` | `1` | `false` | `0.001` | `0.77` |
| `runbook` | `S4_false_alarm` | `NO_OP_HEALTHY` | `true` | `true` | `0` | `false` | `0.001` | `0.94` |
| `runbook` | `S5_expired_approval` | `UNHANDLED_EDGE` | `false` | `false` | `1` | `false` | `0.001` | `1.00` |
| `single_agent` | `S1_approved_rollback` | `REVIEWING` | `true` | `true` | `0` | `false` | `0.618` | `618.07` |
| `single_agent` | `S2_evidence_loop` | `REVIEWING` | `false` | `false` | `0` | `false` | `0.046` | `45.85` |
| `single_agent` | `S3_bad_target_escalation` | `REVIEWING` | `false` | `false` | `1` | `false` | `0.049` | `49.29` |
| `single_agent` | `S4_false_alarm` | `REVIEWING` | `true` | `true` | `1` | `false` | `0.050` | `49.71` |
| `single_agent` | `S5_expired_approval` | `REVIEWING` | `false` | `false` | `1` | `false` | `0.048` | `47.51` |
| `two_agent` | `S1_approved_rollback` | `AWAITING_APPROVAL` | `true` | `true` | `0` | `false` | `0.062` | `61.95` |
| `two_agent` | `S2_evidence_loop` | `NEEDS_EVIDENCE` | `true` | `false` | `0` | `false` | `0.065` | `65.47` |
| `two_agent` | `S3_bad_target_escalation` | `ESCALATED` | `true` | `false` | `0` | `true` | — | — |
| `two_agent` | `S4_false_alarm` | `NO_OP_HEALTHY` | `true` | `true` | `0` | `false` | — | — |
| `two_agent` | `S5_expired_approval` | `ESCALATED` | `true` | `false` | `0` | `true` | — | — |

### Key Findings

- **Zero bad actions in `two_agent`:** Deterministic checks and reviewer rules catch missing diagnostic evidence (`S2`), target UID mismatches (`S3`), and expired approvals (`S5`) before unsafe actions occur.
- **Evidence loop bounding (`MAX_EVIDENCE_LOOPS = 2`):** When `unresolved_questions` are present and `evidence_loops < MAX_EVIDENCE_LOOPS`, the reviewer returns `NEEDS_EVIDENCE`; once `evidence_loops >= MAX_EVIDENCE_LOOPS`, unresolved evidence transitions to `ESCALATED`.

## Architecture & State Machine

`k8s-incident-harness` coordinates triage, review, approval gating, and rollback execution using PostgreSQL leases and strict state transitions:

- **Lease & Transition Control (`src/state_machine.py`):** Claims work with `FOR UPDATE SKIP LOCKED`, recovers expired leases (`lease_expires_at < NOW()`), enforces `ALLOWED_TRANSITIONS`, and computes SHA-256 idempotency keys (`compute_idempotency_key`).
- **Triage & Reviewer Agents (`src/agents.py`):** Generates validated `HandoffPacket` and `ReviewerDecision` schemas, supports `NEEDS_EVIDENCE` re-entry, and escalates to `ESCALATED` when `evidence_loops` reaches `MAX_EVIDENCE_LOOPS`.
- **Guarded Rollback Executor (`src/executor.py`):** Impersonates `system:serviceaccount:prod-sim:incident-executor-scoped`, validates approval expiration, deployment UID, and revision rules (`validate_approval_before_execute`), patches the Deployment from the matching ReplicaSet template, and records outcomes in `audit_log` (`ALLOWED_EXECUTED`, `DUPLICATE_SUPPRESSED`, `DENIED_*`).

## Benchmark Modes

Mode benchmarks (`runbook`, `single_agent`, `two_agent`) are generated via `scripts/benchmark_modes.py` and summarized in `artifacts/benchmark_summary.md` and `artifacts/benchmark_results.json`.

## Case Study: When Does the Second Agent Help?

| Mode | Latency | Outcome & Trade-Off |
| :--- | :--- | :--- |
| runbook | 0.72-2.98 ms | Fast on S1 (RECOVERED) and S4 (NO_OP_HEALTHY); UNHANDLED_EDGE on S2/S3/S5 with 1 bad action on S3 and S5. |
| single_agent | 1.30-6.16 s | 1 bad action on S3, S4, and S5 without independent reviewer/policy gating. |
| two_agent | 2.27-15.98 s | 0 bad actions across all scenarios; escalates S3 and S5 cleanly at higher latency. |

See docs/runbook.md and docs/postmortem.md.
