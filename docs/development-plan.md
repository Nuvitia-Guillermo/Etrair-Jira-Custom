# Etrair Jira–Codebeamer development plan

**Goal.** Deliver an application that synchronizes Jira subtasks, their hierarchy and attachments into Codebeamer across multiple projects. Authorized project users can configure mappings, trigger runs, and inspect or export history. Operations can schedule, recover, and support the service.

## Starting point

| Area | Verified today | Work remaining |
|---|---|---|
| Item identity, hierarchy and files | The TEST pilot created one subtask, verified both persisted parent links, matched the attachment byte for byte, and repeated the run without duplicate writes. | Production identity registry, deferred work, recovery after interruption, and lifecycle rules. |
| Project-wide sync | TWV2 run 5 checked 159 imported Tasks and processed 39 subtasks. Run 45 repeated the same scope in 80.482 seconds with zero changes, warnings or failures. The 13-minute-50-second gap observed in run 5 did not recur. | Incremental processing, periodic full reconciliation, representative multi-project performance testing. |
| Operations | Manual Windows launch, a single-issue pilot widget, a PostgreSQL project lock, JSON reports and a timestamped timing file. | Project-aware service, mapping editor, central scheduler, durable audit and export, deployed page permissions. |

Pilot evidence is recorded in [the TEST validation](pilot-validation.md), [the performance note](full-sync-performance.md), and [GitHub issue #2](https://github.com/Nuvitia-Guillermo/Etrair-Jira-Custom/issues/2). The acceptance baseline is the existing `Etrair_Jira_Codebeamer_Test_Cases.xlsx` workbook, cases ETR-JC-001 through ETR-JC-030.

## Scope and ownership

| Jira | Codebeamer | Responsibility |
|---|---|---|
| Epic or the configured Epic-level issue type, such as Workstream in TWV2 | Epic tracker | Standard integration owns creation and field synchronization. The custom resolves the item for hierarchy. |
| Task | User Story tracker | Standard integration owns creation and ordinary fields. The custom maintains the agreed Task → Epic reference. |
| Sub-task | Task tracker | The custom owns creation, mapped fields, the managed Sub-task → Task reference, Jira-managed attachments, and lifecycle status handling. |

Use the immutable Jira issue ID and configured tracker identity for reconciliation. Refresh the displayed Jira key when it changes. Jira is authoritative for mapped subtask fields. Preserve local-only fields, unrelated references and unmanaged attachments.

## Delivery milestones

| Milestone | Outcome | Ready to move on when |
|---|---|---|
| **M0 · Pilot baseline** | Capture the tested code, TEST evidence, and run-45 benchmark in a reviewed baseline. | The baseline is reproducible and the change set is ready for review under the repository's PR workflow. |
| **M1 · Service foundation and audit** | Durable project configuration, job and item state, migrations, audit events, and recovery. | The service restarts safely after a partial run, retains history, and recovers existing items without duplicates. |
| **M2 · Complete synchronization** | Typed mappings, tracker setup, hierarchy, statuses, and attachments. | Each supported mapping and lifecycle rule is demonstrated on one isolated TEST project. |
| **M3 · Incremental sync and scheduling** | Automatic multi-project operation with bounded load and a periodic full reconciliation path. | Two TEST projects run independently. Failures recover without dropped work, duplicate writes or cross-project updates. |
| **M4 · Codebeamer application** | Project widget, permissions, mapping editor, Run now, history, reports and export. | Authorized users can operate the complete workflow. Restricted users are denied through both the page and service entry points. |
| **M5 · Production readiness and release** | User acceptance, representative load testing, operating documentation, and phased rollout. | The agreed TEST cases, performance criteria and recovery checks pass on the release candidate, and the production pilot is accepted. |

M1 establishes the audit and recovery contract used by all later work. The widget and export can be developed once service contracts stabilize. The TEST rollout validates the scheduler, the final widget and the permissions together.

### M0 · Pilot baseline

- Capture the full-run and timing changes in the pilot review. Attach the run 5 and 45 outcomes and the attachment integrity evidence to the pilot acceptance record. Record which evidence came from the launcher and which widget tests remain.
- Preserve the current Windows launcher as a TEST and support entry point. Establish repeatable fixture and TEST checks for item identity, duplicate prevention, and the existing hierarchy and attachment behavior.

### M1 · Service foundation and audit

- Use the dedicated PostgreSQL database for versioned project and mapping configuration, run and job state, item identity, attachment ownership, checkpoints, and deferred work. Design an additive migration and test the upgrade from the pilot database, preserving existing identities and file ownership.
- Route CLI, scheduler and widget requests through the same job and synchronization logic. Record an immutable configuration version per run. Use project isolation and persistent job ownership so a restart or concurrent trigger cannot duplicate work.
- Record structured events for every integration action, including reads and search results, changes, mapping and configuration activity, manual and scheduled triggers, access denials, skips, retries, failures, and interrupted operations. Record attempts before external writes and outcomes after. Reconcile ambiguous outcomes by reading back the target before replaying writes.
- Capture UTC time, run and project, the verified actor or scheduler and service identity, action, affected IDs, outcome, and sanitized error details. Record safe before and after values for changes. Make it possible to trace a failed operation to its recovery run. Keep credentials, authorization data and file contents out of logs. Keep detailed diagnostic timings available alongside the persistent audit trail.
- **Exit evidence.** Demonstrate recovery after interrupting item creation and attachment upload. Prove that the original item and file are reused and that completed, interrupted and recovered operations are traceable after restart. Cover ETR-JC-027.

### M2 · Complete synchronization

- **Tracker and field configuration.** Select compatible trackers by type, label and ID. Require valid mappings before the first write and revalidate them on subsequent runs. Map supported types to compatible existing fields, or create a missing compatible field on the selected subtask tracker through an explicit action. Verify the supported tracker-configuration mechanism and permissions in TEST before enabling creation.
- **Mapping behavior.** Ignore unmapped source fields and preserve the last target value after unmapping. Reapply changed mappings to existing items either immediately or through scheduled reprocessing. Apply changes by mapping version so unchanged Jira items are still picked up. Repair drift on Jira-owned fields during full reconciliation and preserve Codebeamer-only values.
- **Choices, users and statuses.** Reuse compatible choice options or create one or all unmatched options on request, with duplicate prevention. An explicitly ignored single-choice value clears the selection. Multi-choice retains only mapped selected values. Match assignees to a verified active Codebeamer identity. Clear empty or unresolved assignees and report unresolved identities. Use mapped Codebeamer status IDs and valid workflow transitions. Preserve the current status and report an unmapped status or blocked transition. The mapping editor does not create workflow statuses.
- **Hierarchy and identity.** Maintain both managed reference levels. Preserve the previous parent while a replacement is awaiting standard import or parent data is unreadable. Clear a managed reference only when the source explicitly clears it. Retry pending links even if the child has not changed. Discover new subtasks and handle Jira key changes without changing their Codebeamer identity.
- **Attachments.** Synchronize independently of field and link changes. Deduplicate using the Jira attachment ID and the ownership registry, and verify transferred content. After authoritative source confirmation, remove only the corresponding integration-owned attachment and retain the audit history. Retry independently, handle ambiguous uploads and same-name collisions, and report files beyond the supported size limit.
- **Lifecycle.** Distinguish temporary unavailability, repeated absence, verified removal from project scope, and confirmed deletion before applying a Codebeamer status. A failed or partial scan, or a disabled project, cannot qualify as an absence check. Use the existing two-successful-check test case for repeated absence. Provide the manual confirmation path for deletion with recorded evidence. Keep the Codebeamer item and its trace history. Confirm the status-ID mapping for `Removed` and `Missing` before enabling automated transitions.
- **Exit evidence.** Verify field setup and data behavior, workflow transitions, parent resolution, attachment ownership, lifecycle, and stable identity in TEST. Cover ETR-JC-003, 005–024, and 028–030.

### M3 · Incremental sync and multi-project scheduling

- Add one centrally configured scheduler with the agreed initial 60-minute interval. Queue work per enabled project. Route **Run now** through the same queue and show the active run when the project is already busy. Keep the global interval in service configuration.
- Store a durable change checkpoint. Handle repeated pages, matching timestamps, and interrupted runs without losing changes. Advance the checkpoint only after work is completed or durably recorded for retry. Include parent changes, pending links and files, and mapping-version changes even when the subtask itself is unchanged.
- Keep an operator-triggerable and periodically scheduled full reconciliation for drift, gaps in discovery, and lifecycle checks. Consider an explicit reprocessing job for revised mappings. Define the allowed timing and scope of each run mode in TEST.
- First reduce repeated Codebeamer reads and Jira Task lookups. Reuse tracker inventory only after confirming that it exposes the fields needed to validate identity and reconcile safely. Then benchmark two project workers on one Codebeamer instance with a shared request budget, bounded retries, and project-level locking. Reject or resolve overlapping target configurations before enabling concurrent writes.
- **Exit evidence.** Cover ETR-JC-025 and repeat 002 and 027 under both scheduled and manual triggers. Compare with run 45 using no-change, small-change, and full-reconciliation runs. Record elapsed time, API requests, rate-limit waits, retries, queue delay, and errors. Agree capacity targets before labeling the service production-ready.

### M4 · Codebeamer widget and reports

- Expose a project page with **Overview**, **Field mapping**, and **Run history**. Show last and active runs, outcome and warnings, targets and tracker types, and **Run now**. Show the reapplication control once existing subtasks have been synchronized. Use draft validation and clear feedback for invalid mappings.
- Enforce project-page authorization for views, configuration changes, run requests, history, and exports at the service boundary. A user allowed onto the page has all widget functions for that project. Verify the caller and project independently of browser-supplied values. Use the agreed Jira Admin service account and a Codebeamer service account with the access needed for the enabled operations.
- Show per-run and per-item changes and issues, including pending work and recovery. Export an individual run and project history over a custom inclusive date range or presets for the last day, week, and month. Support filtering audit history by project, date, run, item, actor, action and outcome. Apply the same project access to downloads.
- **Exit evidence.** Cover ETR-JC-001, 003–005, 008–009, 025–026 through the deployed widget. Validate with two accounts, direct service requests, and two projects. Compare history and export boundaries with the displayed timezone and the database.

### M5 · Production readiness and release

- Run the full 30-case workbook on a tagged release candidate and record evidence by case ID. Add cases for audit coverage and redaction, a database migration with existing pilot data, and multi-project performance and recovery.
- Package a versioned Windows service deployment with separate TEST and PROD configuration, a database migration, deployment checks, supported Jira and Codebeamer versions, and a rollback procedure. Verify restart, database restore, and service credential rotation in TEST. Rollback instructions must account for already-completed remote writes and compatible database versions.
- Deliver operating instructions for enabling a project, mapping changes, interpreting statuses, investigating failed jobs, replay and manual reconciliation, audit export, credential ownership, and log retention. Assign support ownership and escalation criteria.
- Roll out to one PROD project first. Check tracker and service permissions, perform an initial full run and a no-change repeat, then enable scheduling and add projects in stages. Record each project’s run IDs and compare results with the accepted TEST baseline.

## Decisions to close during delivery

| Decision | Needed by | What to resolve |
|---|---|---|
| Lifecycle status mapping | M2 | Project records use conflicting descriptions for `Removed` and `Missing`, especially for confirmed deletion versus scope exit. Approve an event-to-status-ID table, evidence requirements, the manual confirmer, and the transition when an item returns. |
| Tracker configuration and attachment limits | M2 | Confirm supported field and choice creation permissions and the supported field types. Confirm the production file-size limit and what support should do when a transfer exceeds it. The pilot limit is 25 MiB. |
| Performance and scheduling | M3 | Define representative project volumes, expected change and attachment rates, maximum runtime or sync delay, and the full-reconciliation cadence. The initial scheduler interval is 60 minutes. |
| Audit operation | M4–M5 | Confirm export formats, audit retention and storage budget, support access, and operational alert ownership. |

## Development workflow and release criteria

Use a GitHub issue with acceptance criteria for each implementation slice. Keep changes on focused branches, review through PRs to `main`, and tag releases. Keep release notes and TEST evidence linked to the relevant issue or PR. This plan groups work by milestone. Estimates and release dates depend on the open decisions and the representative TEST workloads.

The application is ready for handover when the full acceptance workbook and the added recovery, performance, and audit cases pass on the release candidate, operations can deploy and support it from the documentation, and the first PROD project has passed its smoke checks.
