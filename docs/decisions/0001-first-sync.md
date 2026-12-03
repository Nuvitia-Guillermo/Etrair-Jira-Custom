# First synchronization pilot

Jira owns the sub-task's mapped values. The standard integration owns the two parent items. Resolve all three by Jira numeric ID within their configured Codebeamer trackers. Treat the Jira key as mutable. The supplied tracker extracts represent both managed hierarchy links as subjects (field 17). A pending parent keeps the previous link. A confirmed empty parent clears the managed link.

Run the pilot for one configured TEST sub-task. Limit project and tracker selection to server-side configuration. Reconcile item data before transferring files. Record run outcomes and attachment ownership in the custom PostgreSQL database. Serialize project writes. Repeated runs should reuse the same item and attachment.

The service operator configures the pilot. The complete project mapping editor, periodic reconciliation and lifecycle confirmation belong to subsequent increments. Prove the write contracts and page-access boundary in TEST before enabling project users.
