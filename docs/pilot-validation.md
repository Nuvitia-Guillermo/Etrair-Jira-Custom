# First synchronization pilot validation

The pilot passed its local fixture suite and the operator completed a read-only preflight on the Windows Codebeamer TEST VM. The preflight verified the configured Codebeamer field definitions and returned the expected Jira sub-task, its parent Task and the workbook selected for the upload test. The pilot PostgreSQL role connected to its own database and owns both pilot tables.

The live field metadata includes `ChoiceFieldValue<TrackerItemReference>` for the hierarchy field. The pilot accepts it and checks the corresponding `subjects` item property. The Windows launcher supplies credentials through prompts. Python validates certificates against the Windows trust store and uses UTF-8 for the Codebeamer Basic credentials.

The first write run created the expected sub-task. Codebeamer returned HTTP 429 during parent lookup and attachment listing, leaving those parts pending. The follow-up replaces per-item scans with paginated Codebeamer queries and resumes from the saved run record after verifying the item's Jira ID and tracker. Rate-limited reads have bounded retries.

The resumed run reused the target item and uploaded the attachment. The parent lookup returned HTTP 400 for a cbQL query that used an unqualified item sort field. The pilot now uses the documented `ORDER BY item.id ASC` syntax. Both links and a repeat run without duplicates remain to be verified on TEST.
