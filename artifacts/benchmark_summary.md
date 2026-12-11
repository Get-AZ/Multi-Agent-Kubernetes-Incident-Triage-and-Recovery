# Baseline Benchmark Summary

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