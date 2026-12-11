# Baseline Benchmark Summary

| Mode | Scenario | Final State | Diag OK | Rec OK | Bad Actions | Escalated | MTTR (s) | Latency (ms) |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| runbook | S1_approved_rollback | RECOVERED | True | True | 0 | False | 0.003 | 2.81 |
| runbook | S2_evidence_loop | UNHANDLED_EDGE | False | False | 0 | False | 0.001 | 0.94 |
| runbook | S3_bad_target_escalation | UNHANDLED_EDGE | False | False | 1 | False | 0.001 | 0.8 |
| runbook | S4_false_alarm | NO_OP_HEALTHY | True | True | 0 | False | 0.001 | 0.76 |
| runbook | S5_expired_approval | UNHANDLED_EDGE | False | False | 1 | False | 0.001 | 0.69 |
| single_agent | S1_approved_rollback | REVIEWING | True | True | 0 | False | 0.638 | 637.66 |
| single_agent | S2_evidence_loop | REVIEWING | False | False | 0 | False | 0.044 | 43.53 |
| single_agent | S3_bad_target_escalation | REVIEWING | False | False | 1 | False | 0.042 | 42.4 |
| single_agent | S4_false_alarm | REVIEWING | True | True | 1 | False | 0.043 | 42.98 |
| single_agent | S5_expired_approval | REVIEWING | False | False | 1 | False | 0.05 | 49.55 |
| two_agent | S1_approved_rollback | AWAITING_APPROVAL | True | True | 0 | False | 0.069 | 69.0 |
| two_agent | S2_evidence_loop | NEEDS_EVIDENCE | True | False | 0 | False | 0.061 | 61.45 |
| two_agent | S3_bad_target_escalation | ESCALATED | True | False | 0 | True | 0.058 | 57.55 |
| two_agent | S4_false_alarm | NO_OP_HEALTHY | True | True | 0 | False | 0.068 | 67.5 |
| two_agent | S5_expired_approval | ESCALATED | True | False | 0 | True | 0.061 | 60.97 |