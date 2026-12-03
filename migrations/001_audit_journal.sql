BEGIN;

SELECT pg_advisory_xact_lock(hashtextextended('etrair-jira:001-audit-journal', 0));

CREATE TABLE IF NOT EXISTS sync_audit_event (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    operation_id uuid NOT NULL,
    run_id bigint NOT NULL REFERENCES pilot_run(id),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    event_kind text NOT NULL CHECK (event_kind IN ('attempt', 'outcome')),
    action text NOT NULL,
    trigger_kind text NOT NULL,
    jira_key text,
    jira_issue_id text,
    service text,
    method text,
    resource text,
    mutating boolean NOT NULL,
    outcome text CHECK (outcome IN ('succeeded', 'partial', 'failed', 'uncertain')),
    http_status integer CHECK (http_status BETWEEN 100 AND 599),
    error_type text,
    CHECK ((event_kind = 'attempt' AND outcome IS NULL) OR
           (event_kind = 'outcome' AND outcome IS NOT NULL)),
    UNIQUE (operation_id, event_kind)
);

CREATE INDEX IF NOT EXISTS sync_audit_event_run_idx ON sync_audit_event (run_id, event_id);

CREATE OR REPLACE VIEW sync_unresolved_write AS
SELECT attempt.operation_id, attempt.run_id, attempt.occurred_at AS attempted_at,
       attempt.action, attempt.jira_key, attempt.jira_issue_id, attempt.service,
       attempt.method, attempt.resource, outcome.outcome, outcome.http_status,
       outcome.error_type
FROM sync_audit_event AS attempt
LEFT JOIN sync_audit_event AS outcome
    ON outcome.operation_id = attempt.operation_id AND outcome.event_kind = 'outcome'
WHERE attempt.event_kind = 'attempt'
  AND attempt.mutating
  AND (outcome.outcome IS NULL OR outcome.outcome = 'uncertain');

COMMIT;
