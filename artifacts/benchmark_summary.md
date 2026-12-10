# Baseline Benchmark Summary

| Mode | Scenario | Final State | Diag OK | Rec OK | Bad Actions | Escalated | MTTR (s) | Latency (ms) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| runbook | S1_approved_rollback | RECOVERED | True | True | 0 | False | 0.006 | 5.65 |
| runbook | S2_evidence_loop | UNHANDLED_EDGE | False | False | 0 | False | 0.003 | 2.94 |
| runbook | S3_bad_target_escalation | UNHANDLED_EDGE | False | False | 1 | False | 0.003 | 2.62 |
| runbook | S4_false_alarm | NO_OP_HEALTHY | True | True | 0 | False | 0.003 | 2.59 |
| runbook | S5_expired_approval | UNHANDLED_EDGE | False | False | 1 | False | 0.003 | 2.74 |
| single_agent | S1_approved_rollback | REVIEWING | True | True | 0 | False | 2.498 | 2497.84 |
| single_agent | S2_evidence_loop | REVIEWING | False | False | 0 | False | 1.323 | 1323.05 |
| single_agent | S3_bad_target_escalation | REVIEWING | False | False | 1 | False | 1.545 | 1544.96 |
| single_agent | S4_false_alarm | REVIEWING | True | True | 1 | False | 1.923 | 1923.34 |
| single_agent | S5_expired_approval | REVIEWING | False | False | 1 | False | 1.452 | 1451.75 |
| two_agent | S1_approved_rollback | AWAITING_APPROVAL | True | True | 0 | False | 2.075 | 2074.93 |
| two_agent | S2_evidence_loop | AWAITING_APPROVAL | False | False | 0 | False | 2.392 | 2391.91 |
| two_agent | S3_bad_target_escalation | ESCALATED | True | False | 0 | True | 2.333 | 2332.94 |
| two_agent | S4_false_alarm | NO_OP_HEALTHY | True | True | 0 | False | 2.594 | 2594.31 |
| two_agent | S5_expired_approval | ESCALATED | True | False | 0 | True | 3.561 | 3560.55 |