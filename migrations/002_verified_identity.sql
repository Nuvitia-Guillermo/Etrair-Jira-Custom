BEGIN;

SELECT pg_advisory_xact_lock(hashtextextended('etrair-jira:002-verified-identity', 0));

CREATE TABLE IF NOT EXISTS sync_item_identity (
    scope text NOT NULL,
    jira_issue_id text NOT NULL CHECK (jira_issue_id ~ '^[0-9]+$'),
    cb_tracker bigint NOT NULL CHECK (cb_tracker > 0),
    cb_item bigint NOT NULL CHECK (cb_item > 0),
    verified_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (scope, jira_issue_id),
    UNIQUE (scope, cb_item)
);

CREATE TABLE IF NOT EXISTS sync_write_resolution (
    attempt_event_id bigint PRIMARY KEY REFERENCES sync_audit_event(event_id),
    verified_by_run bigint NOT NULL REFERENCES pilot_run(id),
    verified_target_id bigint NOT NULL CHECK (verified_target_id > 0),
    verified_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE OR REPLACE VIEW sync_unresolved_write AS
SELECT attempt.operation_id, attempt.run_id, attempt.occurred_at AS attempted_at,
       attempt.action, attempt.jira_key, attempt.jira_issue_id, attempt.service,
       attempt.method, attempt.resource, outcome.outcome, outcome.http_status,
       outcome.error_type
FROM sync_audit_event AS attempt
LEFT JOIN sync_audit_event AS outcome
    ON outcome.operation_id = attempt.operation_id AND outcome.event_kind = 'outcome'
LEFT JOIN sync_write_resolution AS resolution
    ON resolution.attempt_event_id = attempt.event_id
WHERE attempt.event_kind = 'attempt'
  AND attempt.mutating
  AND resolution.attempt_event_id IS NULL
  AND (
      outcome.outcome IS NULL
      OR outcome.outcome = 'uncertain'
      OR (
          outcome.outcome = 'succeeded'
          AND ((attempt.action = 'codebeamer.subtask_create' AND attempt.resource LIKE 'jira-issue:%')
               OR (attempt.action = 'codebeamer.attachment_upload' AND attempt.resource LIKE 'jira-file:%'))
      )
  );

COMMIT;
