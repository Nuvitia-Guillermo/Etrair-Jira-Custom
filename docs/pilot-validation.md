# First synchronization pilot validation

The pilot passed its local fixture suite and the operator completed a read-only preflight on the Windows Codebeamer TEST VM. The preflight verified the configured Codebeamer field definitions and returned the expected Jira sub-task, its parent Task and the workbook selected for the upload test. The pilot PostgreSQL role connected to its own database and owns both pilot tables.

The live field metadata includes `ChoiceFieldValue<TrackerItemReference>` for the hierarchy field. The pilot accepts it and checks the corresponding `subjects` item property. The Windows launcher supplies credentials through prompts. Python validates certificates against the Windows trust store and uses UTF-8 for the Codebeamer Basic credentials.

The first write run created the expected sub-task. Codebeamer returned HTTP 429 during parent lookup and attachment listing, leaving those parts pending. The follow-up replaces per-item scans with paginated Codebeamer queries and resumes from the saved run record after verifying the item's Jira ID and tracker. Rate-limited reads have bounded retries.

Run 2 reused the target item and uploaded the attachment. The parent lookup returned HTTP 400 for a cbQL query that used an unqualified item sort field.

Run 3 used the documented `ORDER BY item.id ASC` syntax, reused the target item, updated both hierarchy links and reported no warnings. The report contained no additional attachment import.

Run 4 repeated the sync without source edits. It returned the same target item with empty changes and warnings. The operator followed both links in Codebeamer and confirmed the expected Sub-task → Task → Epic chain. Codebeamer showed one attachment. Both workbook downloads were 13,307 bytes, matched byte for byte, and had identical SHA-256 digests.

The first end-to-end TEST pilot passed, including sub-task creation, both persisted hierarchy links, attachment integrity and a repeat run with no writes.
