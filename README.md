# Etrair Jira–Codebeamer Customization

Repository for the Etrair Jira–Codebeamer customization.

## TEST synchronization pilot

The pilot reconciles one configured Jira Cloud sub-task against Codebeamer. It resolves the standard-imported Task and Epic by Jira ID, updates both hierarchy links, and synchronizes attachments independently. The [design decision](docs/decisions/0001-first-sync.md) records the first increment's scope.

1. Install the service dependencies with `python -m pip install -r requirements.txt`.
2. Apply [schema.sql](schema.sql) to the separate TEST PostgreSQL database using the database administrator's normal workflow.
3. Copy [pilot.example.json](pilot.example.json) to `pilot.local.json`. Set the TEST URLs, Jira project and sub-task key, and the three tracker and field IDs. The `text_fields` object maps Jira text field IDs to Codebeamer custom text field IDs. The Task and Epic tracker items must already exist through standard import.
4. Provide `ETRAIR_JIRA_USER`, `ETRAIR_JIRA_TOKEN`, `ETRAIR_CB_USER`, `ETRAIR_CB_PASSWORD` and `ETRAIR_PG_DSN` via the TEST service environment. Use the approved Jira Admin service account and keep credentials outside the repository.
5. Run `python pilot.py pilot.local.json`. Compare the item IDs, both references, attachment content and run reports after two consecutive runs. Exit code 0 indicates success, 2 indicates warnings, and 1 indicates an item sync error.

The pilot checks the configured field definitions against the target Codebeamer instance before writing items. Confirm tracker IDs against the intended TEST project even when the field definitions match.

On Windows, the CLI and widget use the Windows certificate store. Run `& .\Test-Pilot.ps1` from the pilot directory to check the field definitions and read the Jira issue without writing to any service. The launcher expects the virtual environment under `.venv`.

Run `& .\Test-Pilot.ps1 -SaveCredentials` on the pilot VM to enter the Codebeamer login, Jira email and API token, and PostgreSQL pilot password. This creates the Git-ignored `pilot.credentials.local.json` with passwords and token encrypted using Windows DPAPI. Only the same Windows account on the same VM can use the file. Repeat the command to rotate credentials. Without this file, the launcher prompts for the credentials required for the selected operation.

Run `& .\Test-Pilot.ps1 -Sync` after the preflight to reconcile the configured TEST issue. The launcher targets the local `etrair_jira_pilot` database on port 5432 as role `etrair_jira_pilot`. Use the direct Python command above for other database settings.

For a project-wide TEST run, double-click `Run Full Sync.cmd` or run `& .\Test-Pilot.ps1 -FullSync`. Confirm that `pilot.local.json` contains the intended TEST project and trackers before launching. The run discovers all visible Jira sub-tasks in the configured project, reconciles existing standard-imported Task links, and synchronizes sub-task identity, summary, configured text fields, hierarchy and attachments. It saves a full JSON report to `reports\full-sync-<run-id>.json`. A run can take several minutes because Codebeamer requests are paced. A process that already holds the project's database lock prevents a second run.

### Previewing a Jira project import scope

Use the optional `import_scope` block in `pilot.local.json` to choose Jira subtask type IDs, a parent Task or Epic, or both. The `project` key still controls which Jira project is searched. Supplying `jira_project_id` validates that the search still resolves to the intended project identity. Omit `subtask_type_ids` to include all subtask types, or omit `parent` to cover the full Jira project for those types.

```json
{
  "import_scope": {
    "jira_project_id": "10010",
    "subtask_type_ids": ["10003"],
    "parent": {"kind": "epic", "jira_issue_id": "10123"}
  }
}
```

Run `& .\Test-Pilot.ps1 -PreviewScope` to see the matching subtask count, destination tracker ID, and pending parent links before running `-FullSync`. An unreadable parent is reported separately from a confirmed match. A restricted scope reconciles Task → Epic links for the matching subtasks' parent Tasks. The CLI uses these settings until the Codebeamer configuration widget is available.

The project-wide TEST run has the same field mappings and attachment limit as the pilot. Jira issue lifecycle status handling, the project mapping editor and scheduling are separate increments.

Each full run also writes `reports\full-sync-<run-id>.timings.jsonl` as it progresses. The log records UTC start and finish events for console progress, PostgreSQL item records, and API operations. If the run appears stalled, inspect the last start event without a corresponding finish to see what the process was doing. The summary and JSON report include elapsed seconds.

### TEST audit journal

Apply [001 · Audit journal](migrations/001_audit_journal.sql) and [002 · Verified identities](migrations/002_verified_identity.sql) in that order to the pilot database. Use the role that owns the pilot tables and can create tables and views. For a fresh database, apply `schema.sql` first. An existing pilot database keeps its runs and attachment ownership. Then run `& .\Test-Pilot.ps1 -FullSync -Audit` or `& .\Test-Pilot.ps1 -Sync -Audit`. The direct Python equivalent adds `--audit` to a synchronization command.

For a completed or interrupted run, inspect `sync_audit_event` by `run_id` and `event_id`. Query `sync_unresolved_write` for writes whose result or local verification is outstanding. Audited runs reuse a subtask once the same Jira numeric ID is verified in the target tracker. If a previous create or upload is still unresolved, the runner holds a repeated create or upload for investigation. Verify an ambiguous attachment against Jira, the target item, and the ownership registry before clearing it for replay. A filename match alone is insufficient. The audit journal stores request outcomes without credentials, payloads, or attachment content.

To exercise the migration against PostgreSQL, set `ETRAIR_AUDIT_TEST_DSN` to a **disposable TEST database** and run `python -m unittest -v test_sync_audit`. The test uses and removes a uniquely named temporary schema.

The pilot web panel runs with `python pilot_widget.py` and listens on loopback. Set `ETRAIR_PILOT_CONFIG` to the local JSON path, `ETRAIR_WIDGET_ORIGIN` to the externally visible HTTPS origin, and `ETRAIR_GATEWAY_SECRET` to the credential shared with the internal gateway. Expose both widget routes through a gateway that enforces the Codebeamer page's project access, strips any client-supplied gateway header, and injects its own `X-Etrair-Gateway` header. The TEST CLI can exercise the same sync before the gateway is configured.

The pilot caps individual attachments at 25 MiB. A filename collision with an unregistered Codebeamer attachment generates a warning for manual review. This includes an interrupted upload where Codebeamer saved the file before PostgreSQL recorded its ID.

Run the local fixture tests with `python -m unittest -v`.

## Development workflow

1. Capture a change as a GitHub issue with its goal and acceptance criteria.
2. Discuss and record design decisions before implementation.
3. Create a short-lived branch from `main` for each issue.
4. Submit a pull request to `main`; describe the change, validation, and version impact.
5. Merge only after the change is reviewed and its issue is linked.
6. Create a version tag when a release is ready.

See [CONTRIBUTING.md](CONTRIBUTING.md) for branch, commit, and version conventions. See [CHANGELOG.md](CHANGELOG.md) for release notes.
