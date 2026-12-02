# First synchronization pilot validation

The pilot passed its local fixture suite and the operator completed a read-only preflight on the Windows Codebeamer TEST VM. The preflight verified the configured Codebeamer field definitions and returned the expected Jira sub-task, its parent Task and the workbook selected for the upload test. The pilot PostgreSQL role connected to its own database and owns both pilot tables.

The live field metadata includes `ChoiceFieldValue<TrackerItemReference>` for the hierarchy field. The pilot accepts it and checks the corresponding `subjects` item property. The Windows launcher supplies credentials through prompts. Python validates certificates against the Windows trust store and uses UTF-8 for the Codebeamer Basic credentials.

The first write run and repeat run are pending. Record the run IDs, the target item and hierarchy, attachment transfer results and any warnings after validation.
