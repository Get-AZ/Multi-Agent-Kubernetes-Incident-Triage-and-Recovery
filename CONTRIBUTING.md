# Contributing

1. Activate .venv and ensure PostgreSQL and the local kind cluster are running.
2. Apply db/schema.sql and k8s manifests as needed, and avoid leaving synthetic rows in incidents, approvals, or audit_log.
3. Run python -m pytest -v and kubectl get deployments,pods -n prod-sim before committing changes.
