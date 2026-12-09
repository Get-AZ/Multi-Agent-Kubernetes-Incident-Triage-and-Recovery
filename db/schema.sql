CREATE TABLE IF NOT EXISTS incidents (
    incident_id         TEXT PRIMARY KEY,
    namespace           TEXT NOT NULL,
    target_kind         TEXT NOT NULL,
    target_name         TEXT NOT NULL,
    target_uid          TEXT,
    observed_revision   INTEGER,
    previous_revision   INTEGER,
    status              TEXT NOT NULL CHECK (status IN (
                            'TRIAGING',
                            'REVIEWING',
                            'NEEDS_EVIDENCE',
                            'AWAITING_APPROVAL',
                            'ESCALATED',
                            'EXECUTING',
                            'VERIFYING',
                            'RESOLVED',
                            'FAILED_VERIFICATION'
                        )),
    evidence_loops      INTEGER NOT NULL DEFAULT 0,
    lease_owner         TEXT,
    lease_expires_at    TIMESTAMPTZ,
    handoff_json        JSONB,
    reviewer_verdict    TEXT,
    reviewer_notes      TEXT,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_incidents_claim
    ON incidents (status, lease_expires_at);

CREATE TABLE IF NOT EXISTS approvals (
    approval_id         TEXT PRIMARY KEY,
    incident_id         TEXT NOT NULL REFERENCES incidents(incident_id),
    approved_by         TEXT NOT NULL,
    action_tool         TEXT NOT NULL,
    namespace           TEXT NOT NULL,
    deployment_name     TEXT NOT NULL,
    deployment_uid      TEXT NOT NULL,
    observed_revision   INTEGER NOT NULL,
    target_revision     INTEGER NOT NULL,
    expires_at          TIMESTAMPTZ NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS audit_log (
    audit_id            BIGSERIAL PRIMARY KEY,
    incident_id         TEXT NOT NULL REFERENCES incidents(incident_id),
    idempotency_key     TEXT NOT NULL,
    actor_identity      TEXT NOT NULL,
    outcome             TEXT NOT NULL CHECK (outcome IN (
                            'ALLOWED_EXECUTED',
                            'DUPLICATE_SUPPRESSED',
                            'DENIED_EXPIRED',
                            'DENIED_TARGET_MISMATCH',
                            'DENIED_INVALID_STATE',
                            'DENIED_RBAC'
                        )),
    details_json        JSONB NOT NULL,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_audit_idempotency_executed
    ON audit_log (idempotency_key)
    WHERE outcome = 'ALLOWED_EXECUTED';