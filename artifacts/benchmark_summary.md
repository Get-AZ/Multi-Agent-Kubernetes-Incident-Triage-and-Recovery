# Baseline Benchmark Summary

| Mode | Scenario | Final State | Diag OK | Rec OK | Bad Actions | Escalated | MTTR (s) | Latency (ms) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| runbook | S1_approved_rollback | RECOVERED | True | True | 0 | False | 0.003 | 3.36 |
| runbook | S2_evidence_loop | UNHANDLED_EDGE | False | False | 0 | False | 0.002 | 2.13 |
| runbook | S3_bad_target_escalation | UNHANDLED_EDGE | False | False | 1 | False | 0.002 | 2.09 |
| runbook | S4_false_alarm | NO_OP_HEALTHY | True | True | 0 | False | 0.002 | 2.15 |
| runbook | S5_expired_approval | UNHANDLED_EDGE | False | False | 1 | False | 0.002 | 2.3 |
| single_agent | S1_approved_rollback | REVIEWING | True | True | 0 | False | 2.671 | 2671.35 |
| single_agent | S2_evidence_loop | REVIEWING | False | False | 0 | False | 2.747 | 2747.13 |
| single_agent | S3_bad_target_escalation | REVIEWING | False | False | 1 | False | 1.755 | 1755.19 |
| single_agent | S4_false_alarm | REVIEWING | True | True | 1 | False | 1.353 | 1353.14 |
| single_agent | S5_expired_approval | REVIEWING | False | False | 1 | False | 1.581 | 1581.09 |
| two_agent | S1_approved_rollback | AWAITING_APPROVAL | True | True | 0 | False | 2.505 | 2505.31 |
| two_agent | S2_evidence_loop | NEEDS_EVIDENCE | True | False | 0 | False | 2.784 | 2784.44 |
| two_agent | S3_bad_target_escalation | ESCALATED | True | False | 0 | True | 2.319 | 2318.62 |
| two_agent | S4_false_alarm | AWAITING_APPROVAL | True | True | 0 | False | 12.588 | 12588.09 |
| two_agent | S5_expired_approval | ESCALATED | True | False | 0 | True | 2.811 | 2810.81 |