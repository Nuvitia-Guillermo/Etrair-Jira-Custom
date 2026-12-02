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
