# 002. Persistent sync state and audit

- Status: Proposed
- Date: 2026-12-03
- Tracking: [Design #4](https://github.com/Nuvitia-Guillermo/Etrair-Jira-Custom/issues/4) and [implementation #5](https://github.com/Nuvitia-Guillermo/Etrair-Jira-Custom/issues/5)

## Context

The pilot keeps run reports and Jira attachment ownership in PostgreSQL. It matches an existing subtask by its Jira numeric ID in the configured tracker. The JSON reports remain useful for comparing TEST runs. The application also needs a durable audit record when a process stops between a remote write and the following local update.

Storing more in each report would still leave gaps during an interrupted run. Replacing the pilot tables would require migrating and verifying existing ownership data. An additive migration lets the CLI adopt the new journal while keeping the existing reports and attachment registry readable.

## State and logging contract

| Record | Identity and ownership |
|---|---|
| Project integration | A future persisted integration ID identifies the Jira connection and numeric Jira project ID, the Codebeamer instance and project ID, and the saved scope. A configuration revision holds selected Jira issue type IDs, target tracker IDs, and field mappings. Runs use an immutable revision. |
| Managed item | Use the integration ID and numeric Jira issue ID. Record the validated Codebeamer item and tracker IDs. Jira keys and display labels may change. Current tracker discovery remains the safe fallback for pilot records. |
| Run | Reuse the pilot run ID as the first correlation key. Existing reports and attachment ownership stay in place. The service will associate the integration ID, configuration revision, trigger, and verified actor as those controls are introduced. |
| Operation | Allocate an operation ID and persist the attempt before sending an audited remote request. Persist the outcome independently afterwards. Associate reads and writes with the run and Jira item where available. |
| Audit event | Store UTC time, run and operation IDs, action, actor when verified, service, affected IDs, and outcome. Record bounded, structured diagnostics. Keep payloads, response bodies, attachment content, credentials, and raw exception text out of audit events. |

The initial migration adds the journal to the pilot database. The CLI enables it explicitly while the change is validated in TEST. The app writes append-only events. Database grants, retrieval, retention, verified widget user identity, configuration revisions and project-level authorization are subsequent service work. The CLI uses the authenticated service accounts for external calls and records the trigger as CLI. It has no authenticated human identity to attribute.

## Recovery rules

1. A durable attempt with an absent or uncertain outcome marks a write for investigation. The journal cannot make a Jira or Codebeamer call and a PostgreSQL update atomic.
2. Before replay, verify the target. For a created item, look up the numeric Jira ID in the configured tracker and recover the same Codebeamer ID. A duplicate match requires review. For a field or link write, compare the authoritative target state with the intended change.
3. For an attachment, reconcile with recorded ownership. If the upload succeeded but ownership was never saved, verify the attachment before adopting it. A same-name attachment alone cannot establish ownership. Expose ambiguous files for operator resolution and retain the original audit trail.
4. Persist automated verification against the original operation in `sync_write_resolution`. Migration 002 supports recovery of verified subtasks and prevents replay of unresolved creates and uploads. The follow-up operator workflow will record the reviewer and evidence when a person resolves an ambiguous operation. Use the unresolved-write view during TEST investigation.

## Validation and release

- Apply the migration to a fresh pilot schema and a disposable copy with historical runs and attachment ownership. Repeat it and verify preserved rows and views. Keep the migration explicit during deployment.
- Check that the audit records an attempt before a remote request and an outcome afterwards. Abort an audited request if its attempt cannot be saved. Stop further remote requests in the run after an audit persistence failure.
- Simulate interruption after item creation and after file upload. Confirm the attempt remains visible and the recovery plan prevents duplicate work. Verify old pilot launch paths, dry TEST fixtures and live TEST separately before enabling production behavior.
