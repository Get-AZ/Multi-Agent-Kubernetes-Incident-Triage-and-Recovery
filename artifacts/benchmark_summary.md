# Baseline Benchmark Summary

| Mode | Scenario | Final State | Diag OK | Rec OK | Bad Actions | Escalated | MTTR (s) | Latency (ms) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| runbook | S1_approved_rollback | RECOVERED | True | True | 0 | False | 0.003 | 2.95 |
| runbook | S2_evidence_loop | UNHANDLED_EDGE | False | False | 0 | False | 0.001 | 0.93 |
| runbook | S3_bad_target_escalation | UNHANDLED_EDGE | False | False | 1 | False | 0.001 | 0.77 |
| runbook | S4_false_alarm | NO_OP_HEALTHY | True | True | 0 | False | 0.001 | 0.94 |
| runbook | S5_expired_approval | UNHANDLED_EDGE | False | False | 1 | False | 0.001 | 1.0 |
| single_agent | S1_approved_rollback | REVIEWING | True | True | 0 | False | 0.618 | 618.07 |
| single_agent | S2_evidence_loop | REVIEWING | False | False | 0 | False | 0.046 | 45.85 |
| single_agent | S3_bad_target_escalation | REVIEWING | False | False | 1 | False | 0.049 | 49.29 |
| single_agent | S4_false_alarm | REVIEWING | True | True | 1 | False | 0.05 | 49.71 |
| single_agent | S5_expired_approval | REVIEWING | False | False | 1 | False | 0.048 | 47.51 |
| two_agent | S1_approved_rollback | AWAITING_APPROVAL | True | True | 0 | False | 0.062 | 61.95 |
| two_agent | S2_evidence_loop | NEEDS_EVIDENCE | True | False | 0 | False | 0.065 | 65.47 |
| two_agent | S3_bad_target_escalation | ESCALATED | True | False | 0 | True | 0.061 | 60.99 |
| two_agent | S4_false_alarm | NO_OP_HEALTHY | True | True | 0 | False | 0.061 | 60.79 |
| two_agent | S5_expired_approval | ESCALATED | True | False | 0 | True | 0.068 | 67.9 |